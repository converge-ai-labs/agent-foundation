"""Short-transaction repositories for Harness UI durable heads."""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from typing import TYPE_CHECKING, Literal, TypedDict, cast

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    delete,
    exists,
    func,
    literal_column,
    or_,
    select,
    text,
    true,
    tuple_,
    update,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session, aliased, defer

from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.configuration import canonical_digest
from a13n_harness_ui.conversation import ConversationExcerpt
from a13n_harness_ui.environment_bindings import EnvironmentBindingSelection
from a13n_harness_ui.errors import StoreConflictError, StoreError, StoreIntegrityError
from a13n_harness_ui.external_context import ExternalContext
from a13n_harness_ui.link_status import legacy_github_reference
from a13n_harness_ui.model_controls import ModelControlSelection
from a13n_harness_ui.thread_link_models import LinkArtifactView, ThreadLink, ThreadLinkKind, UrlLink, WorktreeLink

from .compaction import CompactionSettlement, settle_compaction
from .contracts import (
    AgentResourceSource,
    ChildExecutionHead,
    ChildOutcome,
    Coordinator,
    EnvironmentBindingHead,
    EnvironmentBindingKey,
    ExecutionStatus,
    GitBranchSnapshot,
    MarkdownSubagentSource,
    ResourceIndexEntry,
    SafeFailure,
    Thread,
    ThreadCompletion,
    ThreadConfiguration,
    ThreadExecution,
    ThreadReadModel,
    ThreadReadReceipt,
    ThreadRunOutput,
    WorkingDirectories,
    WorkingDirectoryMode,
)
from .database import DatabaseSessions, short_session, write_transaction
from .drafts import PromotedDraftHandoff
from .models import (
    WAITING_ROOT,
    AcceptedConfigurationRecord,
    ChildExecutionRecord,
    CompactionRecord,
    ConfigurationSourceRecord,
    CoordinatorRecord,
    CoordinatorWorkerRecord,
    CurrentConfigurationRecord,
    DeletedThreadRecord,
    EnvironmentBindingRecord,
    PlannedRestartRecord,
    ProjectModelPreferenceRecord,
    ResourceIndexRecord,
    ScheduleRecord,
    ShareGrantRecord,
    ThreadConfigurationRecord,
    ThreadLinkRecord,
    ThreadPendingPromptRecord,
    ThreadRecord,
    ThreadRunRecord,
    ToolExecutionHeadRecord,
    WebuiDraftRecord,
    WebuiNewDraftRecord,
)
from .objects import ObjectKind, ObjectRef

if TYPE_CHECKING:
    from a13n_harness_ui.pending_prompt import PendingPrompt, SubmittedPrompt


def _pending_prompt(record: ThreadPendingPromptRecord) -> PendingPrompt:
    from a13n_harness_ui.pending_prompt import PendingPrompt, SubmittedPrompt

    return PendingPrompt(
        record.execution_id, record.context_id, SubmittedPrompt.model_validate_json(record.payload_json)
    )


def _set_prompt_dispatch(row: ThreadPendingPromptRecord, *, uncertain: bool) -> None:
    prompt = _pending_prompt(row).payload
    if prompt.may_have_dispatched != uncertain:
        row.payload_json = prompt.model_copy(update={"may_have_dispatched": uncertain}).model_dump_json()


def _store_pending_prompt(
    session: Session,
    record: ThreadRecord,
    execution_id: str,
    execution_json: str,
    context_id: str | None,
    payload_json: str,
) -> None:
    record.last_execution_json = execution_json
    values = {"execution_id": execution_id, "context_id": context_id, "payload_json": payload_json}
    session.execute(
        insert(ThreadPendingPromptRecord)
        .values(thread_id=record.thread_id, **values)
        .on_conflict_do_update(index_elements=[ThreadPendingPromptRecord.thread_id], set_=values)
    )


class _LinkFields(TypedDict):
    label: str | None
    created_at: datetime
    updated_at: datetime


def _thread_link(row: ThreadLinkRecord) -> ThreadLink:
    details = _LinkFields(label=row.label, created_at=row.created_at, updated_at=row.updated_at)
    if row.kind == "worktree":
        return WorktreeLink(path=row.target, **details)
    return _url_link(row)


def _url_status_snapshot(url: str, raw: str | None) -> tuple[LinkArtifactView | None, str | None]:
    if raw is None:
        return None, None
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None, None
        if "provider" not in data and "project_label" not in data:
            reference = legacy_github_reference(url)
            if reference is None or data.get("kind") != reference.kind or data.get("number") != reference.number:
                return None, None
            data.update(provider=reference.provider, project_label=reference.project_label)
        scope = data.get("credential_scope")
        return LinkArtifactView.model_validate(data, strict=True), scope if isinstance(scope, str) else None
    except ValueError:
        return None, None


def _url_link(row: ThreadLinkRecord) -> UrlLink:
    snapshot, scope = _url_status_snapshot(row.target, row.status_snapshot_json)
    return UrlLink(
        url=row.target,
        label=row.label,
        created_at=row.created_at,
        updated_at=row.updated_at,
        status_snapshot=snapshot,
        status_snapshot_json=row.status_snapshot_json,
        status_scope=scope,
    )


@dataclass(frozen=True, slots=True)
class RetainedThreadRun:
    thread_id: str
    execution: ThreadExecution
    output: ThreadRunOutput | None


@dataclass(frozen=True, slots=True)
class ChildCompletionGuard:
    generation_digest: str
    parent_configuration_version: int
    child_configuration_version: int
    coordinator_configuration_version: int | None = None


if TYPE_CHECKING:
    from a13n_harness_ui.storage.retention import RetentionPlan, RetentionSweep


class ProjectModelPreferenceRepository:
    """Last explicit Model choice per Project, independent of resource definitions."""

    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def get(self, project_id: str) -> str | None:
        async with short_session(self._sessions) as session:
            record = await session.get(ProjectModelPreferenceRecord, project_id)
            return None if record is None else record.model_id

    async def set(self, project_id: str, model_id: str | None) -> None:
        def persist(session: Session) -> None:
            record = session.get(ProjectModelPreferenceRecord, project_id)
            if model_id is None:
                if record is not None:
                    session.delete(record)
            elif record is None:
                session.add(ProjectModelPreferenceRecord(project_id=project_id, model_id=model_id))
            else:
                record.model_id = model_id

        await write_transaction(self._sessions, persist)


class ConfigurationRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def accept(
        self,
        *,
        generation_digest: str,
        generation: ObjectRef,
        sources: Iterable[tuple[str, str, str, str | None]],
        resources: Iterable[ResourceIndexEntry],
        expected_current_digest: str | None,
        accepted_at: datetime | None = None,
    ) -> None:
        _require_kind(generation, ObjectKind.configuration_generation)
        now = _utc(accepted_at)

        def persist(session: Session) -> None:
            current = session.get(CurrentConfigurationRecord, 1)
            actual = None if current is None else current.generation_digest
            if actual not in {expected_current_digest, generation_digest}:
                _conflict("configuration_selection_conflict", expected_current_digest, actual)
            record = session.get(AcceptedConfigurationRecord, generation_digest)
            if record is None:
                session.add(
                    AcceptedConfigurationRecord(
                        generation_digest=generation_digest,
                        object_schema_version=generation.object_schema_version,
                        object_digest=generation.logical_digest,
                        accepted_at=now,
                    )
                )
            else:
                record.object_schema_version = generation.object_schema_version
                record.object_digest = generation.logical_digest
                record.accepted_at = now
                session.execute(
                    delete(ConfigurationSourceRecord).where(
                        ConfigurationSourceRecord.generation_digest == generation_digest
                    )
                )
                session.execute(
                    delete(ResourceIndexRecord).where(ResourceIndexRecord.generation_digest == generation_digest)
                )
            for relative_path, source_digest, resource_kind, resource_id in sources:
                session.add(
                    ConfigurationSourceRecord(
                        generation_digest=generation_digest,
                        relative_path=relative_path,
                        source_digest=source_digest,
                        resource_kind=resource_kind,
                        resource_id=resource_id,
                    )
                )
            for item in resources:
                session.add(
                    ResourceIndexRecord(
                        generation_digest=generation_digest,
                        relative_path=item.relative_path,
                        resource_kind=item.resource_kind,
                        resource_id=item.resource_id,
                        name=item.name,
                        source_digest=item.source_digest,
                        normalized_digest=item.normalized_digest,
                    )
                )
            if current is None:
                session.add(CurrentConfigurationRecord(singleton_id=1, generation_digest=generation_digest))
            else:
                current.generation_digest = generation_digest

        await write_transaction(self._sessions, persist)

    async def current_digest(self) -> str | None:
        async with short_session(self._sessions) as session:
            current = await session.get(CurrentConfigurationRecord, 1)
            return None if current is None else current.generation_digest

    async def current_reference(self) -> ObjectRef | None:
        async with short_session(self._sessions) as session:
            current = await session.get(CurrentConfigurationRecord, 1)
            if current is None:
                return None
            record = await session.get(AcceptedConfigurationRecord, current.generation_digest)
            if record is None:
                raise StoreIntegrityError("Current configuration generation is missing.", code="configuration_missing")
            return _configuration_reference(record)

    async def reference(self, generation_digest: str) -> ObjectRef | None:
        async with short_session(self._sessions) as session:
            record = await session.get(AcceptedConfigurationRecord, generation_digest)
            return None if record is None else _configuration_reference(record)

    async def resource_name(self, generation_digest: str, kind: str, resource_id: str) -> str | None:
        async with short_session(self._sessions) as session:
            return await session.scalar(
                select(ResourceIndexRecord.name).where(
                    ResourceIndexRecord.generation_digest == generation_digest,
                    ResourceIndexRecord.resource_kind == kind,
                    ResourceIndexRecord.resource_id == resource_id,
                )
            )

    async def resources(self, generation_digest: str) -> tuple[ResourceIndexEntry, ...]:
        async with short_session(self._sessions) as session:
            rows = (
                await session.execute(
                    select(ResourceIndexRecord)
                    .where(ResourceIndexRecord.generation_digest == generation_digest)
                    .order_by(ResourceIndexRecord.resource_kind, ResourceIndexRecord.resource_id)
                )
            ).scalars()
            return tuple(
                ResourceIndexEntry(
                    generation_digest=row.generation_digest,
                    resource_kind=row.resource_kind,
                    resource_id=row.resource_id,
                    name=row.name,
                    relative_path=row.relative_path,
                    source_digest=row.source_digest,
                    normalized_digest=row.normalized_digest,
                )
                for row in rows
            )


@dataclass(frozen=True, slots=True)
class DeletionPreviewActiveEntry:
    thread_id: str
    title: str | None
    role: Literal["ordinary", "coordinator", "worker"]
    archived: bool
    active_root: bool
    active_subagents: int
    active_tools: int


@dataclass(frozen=True, slots=True)
class DeletionPreviewState:
    thread_id: str
    expected_version: int
    role: Literal["ordinary", "coordinator", "worker"]
    worker_count: int
    archived_worker_count: int
    active_count: int
    active_worker_count: int
    active_items: tuple[DeletionPreviewActiveEntry, ...]
    workers_digest: str


@dataclass(frozen=True, slots=True)
class DeletedThreadFamily:
    thread_ids: tuple[str, ...]
    detached_draft_ids: tuple[str, ...]


def _family_members(session: Session, root_ids: tuple[str, ...]) -> dict[str, str]:
    """Map each family member to the root it was reached from."""
    root_by_thread: dict[str, str] = {}
    for root_chunk in batched(root_ids, 500, strict=False):
        roots = (
            select(ThreadRecord.thread_id.label("root_id"), ThreadRecord.thread_id.label("thread_id"))
            .where(ThreadRecord.thread_id.in_(root_chunk))
            .cte("thread_families", recursive=True)
        )
        child = aliased(ThreadRecord)
        families = roots.union_all(
            select(roots.c.root_id, child.thread_id).join(roots, child.parent_thread_id == roots.c.thread_id)
        )
        for root_id, member_id in session.execute(select(families.c.root_id, families.c.thread_id)):
            root_by_thread[member_id] = root_id
    return root_by_thread


# Activity lists compare detached SQL values on a cache hit. The projection
# covers the Thread summary and does not load ACP state, external context, or
# storage-only search and retention fields.
_ACTIVITY_THREAD_COLUMNS = (
    ThreadRecord.thread_id,
    ThreadRecord.memory_scope,
    ThreadRecord.app_id,
    ThreadRecord.app_key,
    ThreadRecord.schedule_id,
    ThreadRecord.schedule_occurrence_id,
    ThreadRecord.hidden,
    ThreadRecord.parent_thread_id,
    ThreadRecord.created_at,
    ThreadRecord.updated_at,
    ThreadRecord.metadata_version,
    ThreadRecord.title,
    ThreadRecord.first_input,
    ThreadRecord.latest_input,
    ThreadRecord.latest_reply,
    ThreadRecord.reply_kind,
    ThreadRecord.activity_at,
    ThreadRecord.touched_at,
    ThreadRecord.archived,
    ThreadRecord.archived_at,
    ThreadRecord.starred,
    ThreadRecord.pinned_at,
    ThreadRecord.unread,
    ThreadRecord.read_state_version,
    ThreadRecord.history_revision,
    ThreadRecord.initial_state_schema_version,
    ThreadRecord.initial_state_digest,
    ThreadRecord.continuation_schema_version,
    ThreadRecord.continuation_digest,
    ThreadRecord.read_model_schema_version,
    ThreadRecord.read_model_digest,
    ThreadRecord.read_model_json,
    ThreadRecord.git_branch_snapshot,
    ThreadRecord.last_execution_json,
    ThreadRecord.completion_version,
    ThreadRecord.completion_run_id,
    ThreadRecord.completion_digest,
    ThreadRecord.completed_at,
)
_ACTIVITY_CONFIGURATION_COLUMNS = (
    ThreadConfigurationRecord.thread_id,
    *(column for column in ThreadConfigurationRecord.__table__.columns if column.key != "thread_id"),
)
_ACTIVITY_THREAD_KEYS = tuple(column.key for column in _ACTIVITY_THREAD_COLUMNS)
_ACTIVITY_CONFIGURATION_KEYS = tuple(column.key for column in _ACTIVITY_CONFIGURATION_COLUMNS)


class ThreadRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions
        self._activity_cache: OrderedDict[str, tuple[tuple[object, ...], Thread]] = OrderedDict()

    def _activity_thread(self, row: tuple[object, ...]) -> Thread:
        # Touches and independent mutations need not advance metadata_version.
        # Compare fresh SQLite values, including writes from another App.
        thread_id = cast(str, row[0])
        boundary = len(_ACTIVITY_THREAD_KEYS)
        if row[boundary] is None:
            raise StoreIntegrityError("Thread configuration is missing.", code="thread_configuration_missing")
        cached = self._activity_cache.get(thread_id)
        if cached is not None and cached[0] == row:
            self._activity_cache.move_to_end(thread_id)
            return cached[1]
        thread = ThreadRecord(**dict(zip(_ACTIVITY_THREAD_KEYS, row[:boundary], strict=True)))
        configuration = ThreadConfigurationRecord(
            **dict(zip(_ACTIVITY_CONFIGURATION_KEYS, row[boundary:], strict=True))
        )
        value = _thread_value(thread, _configuration_value(configuration))
        self._activity_cache[thread_id] = (row, value)
        self._activity_cache.move_to_end(thread_id)
        if len(self._activity_cache) > 256:
            self._activity_cache.popitem(last=False)
        return value

    async def acp_state(self, thread_id: str) -> str | None:
        async with short_session(self._sessions) as session:
            record = await session.get(ThreadRecord, thread_id)
            if record is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")
            return record.acp_state_json

    async def idle_acp_state(self, thread_id: str) -> str | None:
        async with short_session(self._sessions) as session:
            row = (
                await session.execute(
                    select(ThreadRecord.acp_state_json, ThreadRecord.last_execution_json).where(
                        ThreadRecord.thread_id == thread_id
                    )
                )
            ).one_or_none()
        if row is None:
            return None
        state, execution = row
        if execution is not None and ThreadExecution.model_validate_json(execution).status in {
            "preparing",
            "running",
            "suspended",
            "unknown",
        }:
            return None
        return state

    async def save_acp_state(self, thread_id: str, value: str) -> tuple[bool, bool]:
        """Save the peer state and report changes to commands and display options."""

        def persist(session: Session) -> tuple[bool, bool]:
            record = session.get(ThreadRecord, thread_id)
            if record is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")
            state = json.loads(value)
            previous = json.loads(record.acp_state_json) if record.acp_state_json else {}
            # Title ownership belongs to the metadata transaction, not a Run snapshot.
            state["peer_title"] = previous.get("peer_title")
            record.acp_state_json = json.dumps(state)
            commands_changed = state.get("commands", []) != previous.get("commands", [])
            options_changed = any(
                state.get(key, {}) != previous.get(key, {})
                for key in ("options", "option_labels", "display_option_ids")
            )
            return commands_changed, options_changed

        return await write_transaction(self._sessions, persist)

    async def external_context(self, thread_id: str) -> ExternalContext:
        """Read a detached latest value without loading or changing a checkpoint."""
        async with short_session(self._sessions) as session:
            record = await session.get(ThreadRecord, thread_id)
            if record is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")
            return ExternalContext.model_validate_json(record.external_context_json or "{}")

    async def replace_external_context(self, thread_id: str, value: ExternalContext) -> None:
        """Replace only business data; never modify configuration or execution authority."""
        encoded = value.model_dump_json()

        def persist(session: Session) -> None:
            result = session.scalar(
                update(ThreadRecord)
                .where(ThreadRecord.thread_id == thread_id)
                .values(external_context_json=encoded)
                .returning(ThreadRecord.thread_id)
            )
            if result is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")

        await write_transaction(self._sessions, persist)

    async def has_legacy_working_directories(self) -> bool:
        async with short_session(self._sessions) as session:
            return bool(
                await session.scalar(
                    select(exists().where(ThreadConfigurationRecord.working_directory_mode == "legacy"))
                )
            )

    async def backfill_working_directories(
        self, *, generation_digest: str | None, projects: dict[str, WorkingDirectories]
    ) -> bool:
        def persist(session: Session) -> bool:
            current = session.get(CurrentConfigurationRecord, 1)
            if (None if current is None else current.generation_digest) != generation_digest:
                return False
            records = (
                session.execute(
                    select(
                        ThreadConfigurationRecord,
                        ThreadRecord.parent_thread_id,
                        CoordinatorWorkerRecord.coordinator_thread_id,
                    )
                    .join(ThreadRecord, ThreadRecord.thread_id == ThreadConfigurationRecord.thread_id)
                    .outerjoin(
                        CoordinatorWorkerRecord,
                        CoordinatorWorkerRecord.worker_thread_id == ThreadConfigurationRecord.thread_id,
                    )
                    .where(ThreadConfigurationRecord.working_directory_mode == "legacy")
                )
            ).all()
            # Resolve owner rows after their own legacy modes have been classified.
            for record, parent_id, owner_id in sorted(records, key=lambda row: row[2] is not None):
                record.working_directory_mode = "custom"
                project = projects.get(record.project_id or "")
                if project is None or parent_id is not None or record.agent_source_kind not in {"agent", "acp_agent"}:
                    continue
                configuration = _configuration_value(record)
                mode: WorkingDirectoryMode = "project"
                expected = project
                if owner_id is not None:
                    owner = session.get(ThreadConfigurationRecord, owner_id)
                    if owner is None or owner.project_id != record.project_id:
                        continue
                    mode = "coordinator"
                    if owner.working_directory_mode == "custom":
                        expected = WorkingDirectories(**_configuration_value(owner).directory_values())
                    elif owner.working_directory_mode != "project":
                        continue
                if configuration.directory_values() == expected.directory_values():
                    record.working_directory_mode = mode
                    record.local_roots_json = "[]"
                    record.environment_bindings_json = "[]"
                    record.browser_bindings_json = "[]"
                    record.default_environment = None
            return True

        return await write_transaction(self._sessions, persist)

    async def create(
        self,
        *,
        thread_id: str,
        configuration: ThreadConfiguration,
        initial_state: ObjectRef,
        parent_thread_id: str | None = None,
        title: str | None = None,
        created_at: datetime | None = None,
        coordinator_thread_id: str | None = None,
        coordinator: bool = False,
        memory_scope: str | None = None,
        acp_state_json: str | None = None,
        app_id: str | None = None,
        app_key: str | None = None,
        hidden: bool = False,
        schedule_id: str | None = None,
        schedule_occurrence_id: str | None = None,
        promoted_draft: PromotedDraftHandoff | None = None,
    ) -> Thread:
        if coordinator and (
            configuration.project_id is None or parent_thread_id is not None or coordinator_thread_id is not None
        ):
            raise StoreConflictError(
                "Only an independent Project root can become a Coordinator.", code="coordinator_promotion_invalid"
            )
        if app_id is not None and (
            parent_thread_id is not None or coordinator_thread_id is not None or coordinator or memory_scope is not None
        ):
            raise StoreConflictError("An App Thread must be an independent root.", code="app_thread_role")
        if (app_id is not None or configuration.agent_source.kind == "app") and (
            configuration.agent_source.kind != "app" or configuration.agent_source.id != app_id
        ):
            raise StoreIntegrityError("App Thread owner must match its Agent source.", code="app_thread_source")
        _validate_directory_owner(
            configuration, parent_thread_id=parent_thread_id, coordinator_thread_id=coordinator_thread_id
        )
        _require_kind(initial_state, ObjectKind.thread_initial_state)
        now = _utc(created_at)

        def persist(session: Session) -> Thread:
            draft_row: WebuiNewDraftRecord | None = None
            if promoted_draft is not None:
                draft_row = session.get(WebuiNewDraftRecord, promoted_draft.draft_id)
                if draft_row is None or draft_row.discarded_at is not None:
                    raise StoreError("Draft not found.", code="draft_missing")
                if draft_row.converted_thread_id is not None:
                    raise StoreConflictError("This draft has already been sent.", code="draft_already_promoted")
                if promoted_draft.expected_version is not None and (
                    draft_row.config_version != promoted_draft.expected_version
                ):
                    raise StoreConflictError(
                        "Draft settings changed elsewhere. Review before sending.",
                        code="draft_config_conflict",
                    )
            if coordinator_thread_id is not None:
                binding = session.scalar(
                    select(CoordinatorRecord).where(CoordinatorRecord.thread_id == coordinator_thread_id)
                )
                owner_configuration = session.get(ThreadConfigurationRecord, coordinator_thread_id)
                owner = session.get(ThreadRecord, coordinator_thread_id)
                if owner is not None and owner.archived:
                    raise StoreConflictError("Restore the Coordinator before adding work.", code="thread_archived")
                if (
                    binding is None
                    or owner_configuration is None
                    or owner_configuration.project_id != configuration.project_id
                    or parent_thread_id is not None
                ):
                    raise StoreIntegrityError(
                        "A worker must be a root in its Coordinator's Project.", code="coordinator_worker_invalid"
                    )
            if session.get(DeletedThreadRecord, thread_id) is not None:
                raise StoreIntegrityError("Deleted Thread identities cannot be reused.", code="thread_deleted")
            if session.get(ThreadRecord, thread_id) is not None:
                raise StoreIntegrityError(
                    "Thread identity already exists; read it before retrying.", code="thread_exists"
                )
            if parent_thread_id is not None and session.get(ThreadRecord, parent_thread_id) is None:
                raise StoreIntegrityError("Parent Thread does not exist.", code="thread_parent_missing")
            values = dict(
                memory_scope=memory_scope,
                app_id=app_id,
                app_key=app_key,
                hidden=hidden,
                schedule_id=schedule_id,
                schedule_occurrence_id=schedule_occurrence_id,
                thread_id=thread_id,
                parent_thread_id=parent_thread_id,
                metadata_version=1,
                title=title,
                acp_state_json=acp_state_json,
                search_text=f"{thread_id}\n{title or ''}".casefold(),
                archived=False,
                created_at=now,
                updated_at=now,
                touched_at=now,
                initial_state_schema_version=initial_state.object_schema_version,
                initial_state_digest=initial_state.logical_digest,
                continuation_schema_version=None,
                continuation_digest=None,
            )
            if app_key is not None:
                statement = insert(ThreadRecord).values(**values)
                record = session.scalar(
                    statement.on_conflict_do_nothing(
                        index_elements=(ThreadRecord.app_id, ThreadRecord.app_key),
                        index_where=and_(ThreadRecord.app_id.is_not(None), ThreadRecord.app_key.is_not(None)),
                    ).returning(ThreadRecord)
                )
                if record is None:
                    row = (session.execute(self._app_thread_query(app_id, app_key))).one()
                    return _thread_value(row[0], _configuration_value(row[1]))
            else:
                record = ThreadRecord(**values)
                session.add(record)
                session.flush()
            session.add(_configuration_record(thread_id, configuration))
            if coordinator:
                session.add(CoordinatorRecord(thread_id=thread_id))
            if coordinator_thread_id is not None:
                session.add(
                    CoordinatorWorkerRecord(worker_thread_id=thread_id, coordinator_thread_id=coordinator_thread_id)
                )
            if promoted_draft is not None and draft_row is not None:
                session.add(
                    WebuiDraftRecord(
                        thread_id=thread_id,
                        draft_id=promoted_draft.draft_id,
                        document_update=promoted_draft.document_update,
                        options_update=promoted_draft.options_update,
                        unsent_since=promoted_draft.unsent_since,
                        updated_at=now,
                    )
                )
                draft_row.converted_thread_id = thread_id
                draft_row.converted_at = now
                draft_row.conversion_source_id = promoted_draft.source_id
                draft_row.unsent_since = None
                draft_row.updated_at = now
            session.flush()
            return _thread_value(record, configuration)

        return await write_transaction(self._sessions, persist)

    @staticmethod
    def _app_thread_query(app_id: str | None, app_key: str):
        return (
            select(ThreadRecord, ThreadConfigurationRecord)
            .join(ThreadConfigurationRecord, ThreadRecord.thread_id == ThreadConfigurationRecord.thread_id)
            .where(ThreadRecord.app_id == app_id, ThreadRecord.app_key == app_key)
        )

    async def waiting_root_ids(self, *, coordinators: Sequence[str] | None = None) -> tuple[str, ...]:
        statement = select(ThreadRecord.thread_id).where(WAITING_ROOT)
        if coordinators is not None:
            # Drive the lookup from the requested owners. An IN subquery on thread
            # lets SQLite scan the broad memory_scope IS NULL index instead.
            worker = CoordinatorWorkerRecord.worker_thread_id
            statement = select(worker).where(
                CoordinatorWorkerRecord.coordinator_thread_id.in_(coordinators),
                statement.where(ThreadRecord.thread_id == worker).exists(),
            )
        async with short_session(self._sessions) as session:
            return tuple(await session.scalars(statement))

    async def app_thread(self, app_id: str, app_key: str) -> Thread | None:
        async with short_session(self._sessions) as session:
            row = (await session.execute(self._app_thread_query(app_id, app_key))).one_or_none()
            return None if row is None else _thread_value(row[0], _configuration_value(row[1]))

    async def save_git_branch_snapshot(
        self, thread: Thread, links: Sequence[WorktreeLink], snapshot: GitBranchSnapshot | None
    ) -> bool:
        if snapshot == thread.git_branch_snapshot:
            return False
        # Do not overwrite a newer observation or change navigation time or metadata versions.
        thread_id = thread.thread_id
        before = thread.git_branch_snapshot.model_dump_json() if thread.git_branch_snapshot is not None else None
        after = snapshot.model_dump_json() if snapshot is not None else None
        configuration_version_matches = (
            select(ThreadConfigurationRecord.thread_id)
            .where(
                ThreadConfigurationRecord.thread_id == thread_id,
                ThreadConfigurationRecord.version == thread.configuration.version,
            )
            .exists()
        )

        def persist(session: Session) -> bool:
            current_links = session.execute(
                select(ThreadLinkRecord.target, ThreadLinkRecord.created_at)
                .where(ThreadLinkRecord.thread_id == thread_id, ThreadLinkRecord.kind == "worktree")
                .order_by(ThreadLinkRecord.created_at, ThreadLinkRecord.target)
            )
            if [tuple(row) for row in current_links] != [(link.path, link.created_at) for link in links]:
                return False
            result = session.execute(
                update(ThreadRecord)
                .where(
                    ThreadRecord.thread_id == thread_id,
                    configuration_version_matches,
                    ThreadRecord.git_branch_snapshot.is_not_distinct_from(before),
                )
                .values(git_branch_snapshot=after)
                .returning(ThreadRecord.thread_id)
            )
            return result.scalar_one_or_none() is not None

        return await write_transaction(self._sessions, persist)

    async def links(self, thread_id: str) -> tuple[ThreadLink, ...]:
        async with short_session(self._sessions) as session:
            rows = await session.scalars(
                select(ThreadLinkRecord)
                .where(ThreadLinkRecord.thread_id == thread_id)
                .order_by(ThreadLinkRecord.created_at, ThreadLinkRecord.kind, ThreadLinkRecord.target)
            )
            return tuple(_thread_link(row) for row in rows)

    async def url_links_for_threads(self, thread_ids: Sequence[str]) -> dict[str, tuple[UrlLink, ...]]:
        links: dict[str, list[UrlLink]] = {}
        async with short_session(self._sessions) as session:
            rows = await session.scalars(
                select(ThreadLinkRecord)
                .where(ThreadLinkRecord.thread_id.in_(thread_ids), ThreadLinkRecord.kind == "url")
                .order_by(ThreadLinkRecord.created_at.desc(), ThreadLinkRecord.target)
            )
            for row in rows:
                links.setdefault(row.thread_id, []).append(_url_link(row))
        return {thread_id: tuple(items) for thread_id, items in links.items()}

    async def save_url_link_statuses(
        self, thread_id: str, updates: Sequence[tuple[UrlLink, LinkArtifactView | None, str | None]]
    ) -> bool:
        if not updates:
            return False

        def persist(session: Session) -> bool:
            changed = False
            for link, status, scope in updates:
                raw = (
                    json.dumps({**status.model_dump(), "credential_scope": scope}, separators=(",", ":"))
                    if status is not None
                    else None
                )
                result = session.execute(
                    update(ThreadLinkRecord)
                    .where(
                        ThreadLinkRecord.thread_id == thread_id,
                        ThreadLinkRecord.kind == "url",
                        ThreadLinkRecord.target == link.url,
                        ThreadLinkRecord.created_at == link.created_at,
                        # Compare the stored encoding, including legacy GitHub or malformed JSON.
                        ThreadLinkRecord.status_snapshot_json.is_not_distinct_from(link.status_snapshot_json),
                    )
                    .values(status_snapshot_json=raw)
                    .returning(ThreadLinkRecord.target)
                )
                if result.scalar_one_or_none() is not None:
                    changed = True
            return changed

        return await write_transaction(self._sessions, persist)

    async def clear_url_link_statuses(self, matches: Callable[[str, str | None], bool]) -> set[str]:
        """Redact snapshots for a resource or a revoked binding across owner Threads."""
        snapshot = ThreadLinkRecord.status_snapshot_json
        retained = (ThreadLinkRecord.kind == "url", snapshot.is_not(None))
        scope = case((func.json_valid(snapshot), func.json_extract(snapshot, "$.credential_scope")))
        changed: set[str] = set()

        def persist(session: Session) -> None:
            rows = session.execute(select(ThreadLinkRecord.thread_id, ThreadLinkRecord.target, scope).where(*retained))
            keys = (
                (thread_id, target)
                for thread_id, target, value in rows
                if matches(target, value if isinstance(value, str) else None)
            )
            for batch in batched(keys, 400, strict=False):
                threads = session.scalars(
                    update(ThreadLinkRecord)
                    .where(*retained, tuple_(ThreadLinkRecord.thread_id, ThreadLinkRecord.target).in_(batch))
                    .values(status_snapshot_json=None)
                    .returning(ThreadLinkRecord.thread_id)
                )
                changed.update(threads)

        await write_transaction(self._sessions, persist)
        return changed

    async def link(self, thread_id: str, kind: ThreadLinkKind, target: str, label: str | None) -> ThreadLink:
        now = datetime.now(UTC)
        statement = insert(ThreadLinkRecord).values(
            thread_id=thread_id, kind=kind, target=target, label=label, created_at=now, updated_at=now
        )

        def persist(session: Session) -> ThreadLink:
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=[ThreadLinkRecord.thread_id, ThreadLinkRecord.kind, ThreadLinkRecord.target],
                    set_={"label": label, "updated_at": now},
                    where=ThreadLinkRecord.label.is_distinct_from(label),
                )
            )
            row = session.get_one(ThreadLinkRecord, (thread_id, kind, target))
            return _thread_link(row)

        return await write_transaction(self._sessions, persist)

    async def unlink(self, thread_id: str, kind: ThreadLinkKind, target: str) -> bool:
        def persist(session: Session) -> bool:
            result = session.execute(
                delete(ThreadLinkRecord)
                .where(
                    ThreadLinkRecord.thread_id == thread_id,
                    ThreadLinkRecord.kind == kind,
                    ThreadLinkRecord.target == target,
                )
                .returning(ThreadLinkRecord.target)
            )
            removed = result.scalar_one_or_none() is not None
            if removed and kind == "worktree":
                session.execute(
                    update(ThreadRecord).where(ThreadRecord.thread_id == thread_id).values(git_branch_snapshot=None)
                )
            return removed

        return await write_transaction(self._sessions, persist)

    async def fork(
        self,
        *,
        source: Thread,
        target_configuration: ThreadConfiguration | None = None,
        thread_id: str,
        initial_state: ObjectRef,
        excerpt: ConversationExcerpt,
        historical: bool = False,
        continuation: ObjectRef | None,
        read_model: ThreadReadModel | None,
        acp_state_json: str | None = None,
    ) -> Thread:
        """Publish a complete copy only while the captured source remains eligible."""
        _require_kind(initial_state, ObjectKind.thread_initial_state)
        if continuation is not None:
            _require_kind(continuation, ObjectKind.continuation)
        now = datetime.now(UTC)

        def persist(session: Session) -> Thread:
            if session.get(DeletedThreadRecord, thread_id) is not None:
                raise StoreIntegrityError("Deleted Thread identities cannot be reused.", code="thread_deleted")
            current = session.get(ThreadRecord, source.thread_id)
            configuration = session.get(ThreadConfigurationRecord, source.thread_id)
            if current is None or configuration is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")
            if (
                current.parent_thread_id is not None
                or current.memory_scope is not None
                or source.configuration.agent_source.kind not in {"agent", "acp_agent"}
                or session.get(CoordinatorRecord, source.thread_id) is not None
                or session.get(CoordinatorWorkerRecord, source.thread_id) is not None
            ):
                raise StoreConflictError(
                    "Only independent ordinary Threads can be forked.", code="thread_fork_unsupported"
                )
            if (
                current.metadata_version != source.metadata_version
                or _configuration_value(configuration) != source.configuration
                or (not historical and _continuation_ref(current) != source.continuation)
            ):
                raise StoreConflictError(
                    "The source Thread changed while copying. Fork it again.", code="thread_fork_conflict"
                )
            name = source.title or source.excerpt.first_input or "Untitled chat"
            base = re.sub(r" \(([2-9]|[1-9]\d+)\)$", "", name).rstrip() or name
            # Allocate inside the publication transaction, including archived siblings.
            used = set(
                session.scalars(
                    select(ThreadRecord.title)
                    .join(ThreadConfigurationRecord)
                    .where(
                        ThreadConfigurationRecord.project_id == source.configuration.project_id,
                        ThreadRecord.title.startswith(base[:480], autoescape=True),
                    )
                )
            )
            number = 2
            while True:
                suffix = f" ({number})"
                title = base[: 512 - len(suffix)].rstrip() + suffix
                if title not in used:
                    break
                number += 1
            record = ThreadRecord(
                thread_id=thread_id,
                metadata_version=1,
                title=title,
                archived=source.archived,
                archived_at=now if source.archived else None,
                starred=source.starred,
                first_input=excerpt.first_input,
                latest_input=excerpt.latest_input,
                latest_reply=excerpt.latest_reply,
                reply_kind=excerpt.reply_kind,
                created_at=now,
                updated_at=now,
                touched_at=now,
                activity_at=source.activity_at,
                initial_state_schema_version=initial_state.object_schema_version,
                initial_state_digest=initial_state.logical_digest,
                continuation_schema_version=continuation.object_schema_version if continuation else None,
                continuation_digest=continuation.logical_digest if continuation else None,
                read_model_schema_version=continuation.object_schema_version if continuation else None,
                read_model_digest=continuation.logical_digest if continuation else None,
                read_model_json=read_model.model_dump_json() if read_model else None,
                acp_state_json=acp_state_json,
            )
            record.search_text = _search_text(record)
            session.add(record)
            session.flush()
            copied_configuration = (target_configuration or source.configuration).model_copy(update={"version": 1})
            session.add(_configuration_record(thread_id, copied_configuration))
            links = session.scalars(select(ThreadLinkRecord).where(ThreadLinkRecord.thread_id == source.thread_id))
            session.add_all(
                ThreadLinkRecord(
                    thread_id=thread_id,
                    kind=link.kind,
                    target=link.target,
                    label=link.label,
                    status_snapshot_json=link.status_snapshot_json,
                    created_at=link.created_at,
                    updated_at=link.updated_at,
                )
                for link in links
            )
            session.flush()
            return _thread_value(record, copied_configuration)

        return await write_transaction(self._sessions, persist)

    async def promote_coordinator(
        self,
        thread_id: str,
        *,
        clear_acp_state: bool = False,
        acp_state_json: str | None = None,
    ) -> bool:
        """Atomically establish a one-way role; worker ownership is never inferred."""

        def persist(session: Session) -> bool:
            if session.get(CoordinatorRecord, thread_id) is not None:
                return False
            thread = session.get(ThreadRecord, thread_id)
            configuration = session.get(ThreadConfigurationRecord, thread_id)
            worker = session.get(CoordinatorWorkerRecord, thread_id)
            if thread is not None and thread.app_id is not None:
                raise StoreConflictError("An App Thread must be an independent root.", code="app_thread_role")
            if thread is None or configuration is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")
            if worker is not None or thread.parent_thread_id is not None or configuration.project_id is None:
                raise StoreConflictError(
                    "Only an independent Project root can become a Coordinator.", code="coordinator_promotion_invalid"
                )
            if thread.archived:
                raise StoreConflictError("Restore the Thread before converting it.", code="thread_archived")
            session.add(CoordinatorRecord(thread_id=thread_id))
            if clear_acp_state:
                thread.acp_state_json = acp_state_json
            return True

        return await write_transaction(self._sessions, persist)

    async def coordinators(self, thread_ids: tuple[str, ...] | None = None) -> dict[str, Coordinator]:
        if thread_ids is not None and not thread_ids:
            return {}
        async with short_session(self._sessions) as session:
            statement = select(CoordinatorRecord)
            if thread_ids is not None:
                statement = statement.where(CoordinatorRecord.thread_id.in_(thread_ids))
            records = await session.scalars(statement)
            return {
                record.thread_id: Coordinator(thread_id=record.thread_id, auto_followup=record.auto_followup)
                for record in records
            }

    async def roles(self, thread_ids: tuple[str, ...]) -> tuple[dict[str, str], dict[str, Coordinator], dict[str, int]]:
        if not thread_ids:
            return {}, {}, {}
        async with short_session(self._sessions) as session:
            owner_rows = await session.scalars(
                select(CoordinatorWorkerRecord).where(CoordinatorWorkerRecord.worker_thread_id.in_(thread_ids))
            )
            owners = {row.worker_thread_id: row.coordinator_thread_id for row in owner_rows}
            coordinator_rows = (
                await session.execute(
                    select(CoordinatorRecord, _unarchived_worker_count()).where(
                        CoordinatorRecord.thread_id.in_(thread_ids)
                    )
                )
            ).all()
            coordinators = {
                record.thread_id: Coordinator(thread_id=record.thread_id, auto_followup=record.auto_followup)
                for record, _ in coordinator_rows
            }
            return owners, coordinators, {record.thread_id: count for record, count in coordinator_rows}

    async def set_auto_followup(self, thread_id: str, auto_followup: bool) -> None:
        def persist(session: Session) -> None:
            record = session.get(CoordinatorRecord, thread_id)
            if record is None:
                raise StoreIntegrityError("Coordinator does not exist.", code="coordinator_missing")
            record.auto_followup = auto_followup

        await write_transaction(self._sessions, persist)

    async def is_coordinator(self, thread_id: str) -> bool:
        return thread_id in await self.coordinators((thread_id,))

    async def configurations_for(self, thread_ids: set[str]) -> dict[str, ThreadConfiguration]:
        if not thread_ids:
            return {}
        async with short_session(self._sessions) as session:
            rows = await session.scalars(
                select(ThreadConfigurationRecord).where(ThreadConfigurationRecord.thread_id.in_(thread_ids))
            )
            return {row.thread_id: _configuration_value(row) for row in rows}

    async def worker_owners(self, thread_ids: tuple[str, ...]) -> dict[str, str]:
        if not thread_ids:
            return {}
        async with short_session(self._sessions) as session:
            rows = await session.scalars(
                select(CoordinatorWorkerRecord).where(CoordinatorWorkerRecord.worker_thread_id.in_(thread_ids))
            )
            return {row.worker_thread_id: row.coordinator_thread_id for row in rows}

    async def unarchived_worker_owners(self, worker_thread_ids: Iterable[str]) -> set[str]:
        """Return Coordinator IDs that own any of the given unarchived workers."""
        return set(await self.unarchived_worker_counts(worker_thread_ids))

    async def unarchived_worker_counts(self, worker_thread_ids: Iterable[str]) -> dict[str, int]:
        ids = tuple(set(worker_thread_ids))
        if not ids:
            return {}
        async with short_session(self._sessions) as session:
            rows = await session.execute(
                select(CoordinatorWorkerRecord.coordinator_thread_id, func.count())
                .join(ThreadRecord, ThreadRecord.thread_id == CoordinatorWorkerRecord.worker_thread_id)
                .where(
                    CoordinatorWorkerRecord.worker_thread_id.in_(ids),
                    ThreadRecord.archived.is_(False),
                )
                .group_by(CoordinatorWorkerRecord.coordinator_thread_id)
            )
            return {owner: count for owner, count in rows}

    async def active_workers_for_pinned(self, active_thread_ids: Iterable[str]) -> tuple[Thread, ...]:
        """Return unarchived active workers whose owning Coordinator is pinned and unarchived."""
        ids = tuple(set(active_thread_ids))
        if not ids:
            return ()
        owner = aliased(ThreadRecord)
        async with short_session(self._sessions) as session:
            records = await session.execute(
                select(ThreadRecord, ThreadConfigurationRecord)
                .options(
                    defer(ThreadRecord.search_text, raiseload=True),
                    defer(ThreadRecord.external_context_json, raiseload=True),
                    defer(ThreadRecord.acp_state_json, raiseload=True),
                )
                .join(ThreadConfigurationRecord, ThreadConfigurationRecord.thread_id == ThreadRecord.thread_id)
                .join(CoordinatorWorkerRecord, CoordinatorWorkerRecord.worker_thread_id == ThreadRecord.thread_id)
                .join(owner, owner.thread_id == CoordinatorWorkerRecord.coordinator_thread_id)
                .where(
                    ThreadRecord.thread_id.in_(ids),
                    ThreadRecord.archived.is_(False),
                    ThreadRecord.memory_scope.is_(None),
                    ThreadRecord.parent_thread_id.is_(None),
                    owner.pinned_at.is_not(None),
                    owner.archived.is_(False),
                )
            )
            return tuple(
                _thread_value(record, _configuration_value(configuration)) for record, configuration in records
            )

    async def directory_followers(self, coordinator_thread_id: str) -> tuple[str, ...]:
        async with short_session(self._sessions) as session:
            workers = await session.scalars(
                select(CoordinatorWorkerRecord.worker_thread_id)
                .join(
                    ThreadConfigurationRecord,
                    ThreadConfigurationRecord.thread_id == CoordinatorWorkerRecord.worker_thread_id,
                )
                .where(
                    CoordinatorWorkerRecord.coordinator_thread_id == coordinator_thread_id,
                    ThreadConfigurationRecord.working_directory_mode == "coordinator",
                )
            )
            return tuple(workers)

    async def coordinator_worker_ids(self, coordinator_thread_id: str) -> tuple[str, ...]:
        async with short_session(self._sessions) as session:
            return tuple(
                sorted(
                    await session.scalars(
                        select(CoordinatorWorkerRecord.worker_thread_id).where(
                            CoordinatorWorkerRecord.coordinator_thread_id == coordinator_thread_id
                        )
                    )
                )
            )

    async def family_thread_ids(self, root_ids: tuple[str, ...]) -> tuple[str, ...]:
        """Return every root and recursive descendant Thread ID for the given roots."""
        if not root_ids:
            return ()
        async with short_session(self._sessions) as session:
            return tuple(await session.run_sync(_family_members, root_ids))

    async def non_terminal_tool_executions(self, thread_ids: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        """Return (thread_id, execution_id) pairs for non-terminal retained tool executions."""
        if not thread_ids:
            return ()
        results: list[tuple[str, str]] = []
        async with short_session(self._sessions) as session:
            for offset in range(0, len(thread_ids), 500):
                chunk = thread_ids[offset : offset + 500]
                rows = (
                    await session.execute(
                        select(ToolExecutionHeadRecord.thread_id, ToolExecutionHeadRecord.execution_id).where(
                            ToolExecutionHeadRecord.thread_id.in_(chunk),
                            ToolExecutionHeadRecord.terminal.is_(False),
                        )
                    )
                ).all()
                results.extend((row[0], row[1]) for row in rows)
        return tuple(results)

    async def deletion_preview(
        self,
        thread_id: str,
        *,
        active_root_ids: Callable[[Iterable[str]], frozenset[str]],
        active_execution_ids: frozenset[str],
        busy_thread_ids: frozenset[str],
        max_active_items: int = 5,
    ) -> DeletionPreviewState:
        """Compute owned worker counts, active items, and worker-set digest for deletion confirmation."""
        async with short_session(self._sessions) as session:
            # SQLite's legacy transaction mode does not begin on SELECT.
            await session.execute(text("BEGIN"))
            root = await session.get(ThreadRecord, thread_id)
            if root is None:
                raise StoreConflictError("Thread does not exist.", code="thread_not_found")
            is_coordinator = (await session.get(CoordinatorRecord, thread_id)) is not None
            is_worker = False if is_coordinator else (await session.get(CoordinatorWorkerRecord, thread_id)) is not None
            role: Literal["ordinary", "coordinator", "worker"] = (
                "coordinator" if is_coordinator else ("worker" if is_worker else "ordinary")
            )
            worker_rows = (
                (
                    await session.execute(
                        select(
                            ThreadRecord.thread_id,
                            ThreadRecord.title,
                            ThreadRecord.first_input,
                            ThreadRecord.archived,
                        )
                        .join(
                            CoordinatorWorkerRecord, CoordinatorWorkerRecord.worker_thread_id == ThreadRecord.thread_id
                        )
                        .where(CoordinatorWorkerRecord.coordinator_thread_id == thread_id)
                        .order_by(ThreadRecord.thread_id)
                    )
                ).all()
                if is_coordinator
                else []
            )
            worker_ids = tuple(row[0] for row in worker_rows)
            archived_worker_count = sum(1 for row in worker_rows if row[3])
            root_ids = (thread_id, *worker_ids)
            root_by_thread = await session.run_sync(_family_members, root_ids)
            busy_roots = {root_by_thread[mid] for mid in busy_thread_ids if mid in root_by_thread}
            tool_counts: dict[str, int] = {}
            subagent_counts: dict[str, int] = {}
            member_ids = tuple(root_by_thread)
            active_exec_list = tuple(active_execution_ids)
            for offset in range(0, len(member_ids), 500):
                chunk = member_ids[offset : offset + 500]
                for mid, count in (
                    await session.execute(
                        select(ToolExecutionHeadRecord.thread_id, func.count(ToolExecutionHeadRecord.execution_id))
                        .where(
                            ToolExecutionHeadRecord.thread_id.in_(chunk),
                            ToolExecutionHeadRecord.terminal.is_(False),
                        )
                        .group_by(ToolExecutionHeadRecord.thread_id)
                    )
                ).all():
                    owner_root = root_by_thread[mid]
                    tool_counts[owner_root] = tool_counts.get(owner_root, 0) + int(count)
                if active_exec_list:
                    for exec_offset in range(0, len(active_exec_list), 400):
                        exec_chunk = active_exec_list[exec_offset : exec_offset + 400]
                        for mid, count in (
                            await session.execute(
                                select(
                                    ChildExecutionRecord.child_thread_id, func.count(ChildExecutionRecord.execution_id)
                                )
                                .where(
                                    ChildExecutionRecord.child_thread_id.in_(chunk),
                                    ChildExecutionRecord.execution_id.in_(exec_chunk),
                                )
                                .group_by(ChildExecutionRecord.child_thread_id)
                            )
                        ).all():
                            owner_root = root_by_thread[mid]
                            subagent_counts[owner_root] = subagent_counts.get(owner_root, 0) + int(count)
            live_roots = active_root_ids(root_ids)

            def build_active(
                rid: str,
                title: str | None,
                first_input: str,
                item_role: Literal["ordinary", "coordinator", "worker"],
                archived: bool,
            ) -> DeletionPreviewActiveEntry | None:
                is_live_root = rid in live_roots
                subagents = subagent_counts.get(rid, 0)
                tools = tool_counts.get(rid, 0)
                if not (is_live_root or subagents or tools or rid in busy_roots):
                    return None
                if not is_live_root and not subagents and not tools and rid in busy_roots:
                    tools = 1
                display = title or first_input or None
                return DeletionPreviewActiveEntry(
                    thread_id=rid,
                    title=display,
                    role=item_role,
                    archived=archived,
                    active_root=is_live_root,
                    active_subagents=subagents,
                    active_tools=tools,
                )

            target_entry = build_active(thread_id, root.title, root.first_input, role, root.archived)
            worker_entries = [
                entry
                for wid, wtitle, wfirst, warchived in worker_rows
                if (entry := build_active(wid, wtitle, wfirst, "worker", warchived)) is not None
            ]
            worker_entries.sort(key=lambda item: (item.archived, (item.title or "").casefold(), item.thread_id))
            all_active = ([target_entry] if target_entry is not None else []) + worker_entries
            return DeletionPreviewState(
                thread_id=thread_id,
                expected_version=root.metadata_version,
                role=role,
                worker_count=len(worker_ids),
                archived_worker_count=archived_worker_count,
                active_count=len(all_active),
                active_worker_count=len(worker_entries),
                active_items=tuple(all_active[:max_active_items]),
                workers_digest=canonical_digest(worker_ids),
            )

    async def touch(self, thread_id: str, *, touched_at: datetime | None = None) -> None:
        """Advance navigation recency without changing content or metadata versions."""

        now = _utc(touched_at)
        current = func.coalesce(ThreadRecord.touched_at, ThreadRecord.created_at)

        def persist(session: Session) -> None:
            touched = session.scalar(
                update(ThreadRecord)
                .where(ThreadRecord.thread_id == thread_id)
                .values(touched_at=case((current < now, now), else_=current))
                .returning(ThreadRecord.thread_id)
            )
            if touched is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")

        await write_transaction(self._sessions, persist)

    async def get_pending_prompt(self, thread_id: str) -> PendingPrompt | None:
        async with short_session(self._sessions) as session:
            row = await session.get(ThreadPendingPromptRecord, thread_id)
            return _pending_prompt(row) if row is not None else None

    async def admit_pending_prompt(
        self,
        thread_id: str,
        execution: ThreadExecution,
        prompt: SubmittedPrompt,
        *,
        context_id: str | None,
        retry_of: str | None = None,
    ) -> None:
        snapshot = execution.model_dump_json()
        payload = prompt.model_dump_json()

        def persist(session: Session) -> None:
            record = session.get(ThreadRecord, thread_id)
            if record is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")
            if retry_of is not None:
                row = session.get(ThreadPendingPromptRecord, thread_id)
                previous = (
                    ThreadExecution.model_validate_json(record.last_execution_json)
                    if record.last_execution_json is not None
                    else None
                )
                if (
                    row is None
                    or row.execution_id != retry_of
                    or record.archived
                    or not _pending_prompt(row).can_retry(previous, record.continuation_digest)
                    or prompt.had_deferred_decisions
                    or record.continuation_digest != context_id
                ):
                    raise StoreConflictError(
                        "This prompt is no longer eligible for Retry.", code="pending_prompt_stale"
                    )
            if record.continuation_digest != context_id or record.archived:
                raise StoreConflictError(
                    "The conversation changed before admission.", code="thread_continuation_conflict"
                )
            _store_pending_prompt(session, record, execution.execution_id, snapshot, context_id, payload)

        await write_transaction(self._sessions, persist)

    async def set_pending_prompt_dispatch(self, thread_id: str, execution_id: str, uncertain: bool) -> None:
        def persist(session: Session) -> None:
            row = session.get(ThreadPendingPromptRecord, thread_id)
            if row is not None and row.execution_id == execution_id:
                _set_prompt_dispatch(row, uncertain=uncertain)

        await write_transaction(self._sessions, persist)

    async def save_execution(
        self, thread_id: str, value: ThreadExecution, retained: bool = False, output: ThreadRunOutput | None = None
    ) -> bool:
        """Replace on admission; later transitions can only update that same attempt."""

        def persist(session: Session) -> bool:
            record = session.get(ThreadRecord, thread_id)
            if record is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")
            previous = (
                ThreadExecution.model_validate_json(record.last_execution_json)
                if record.last_execution_json is not None
                else None
            )
            current = value.status == "preparing" or (
                previous is not None and previous.execution_id == value.execution_id
            )
            snapshot = value.model_dump_json()
            if current:
                record.last_execution_json = snapshot
            if not retained or value.run_id is None:
                return current
            row = session.get(ThreadRunRecord, value.run_id)
            if row is None:
                if not current:
                    return False
                row = ThreadRunRecord(run_id=value.run_id, thread_id=thread_id, execution_json=snapshot)
                session.add(row)
            elif (
                row.thread_id != thread_id
                or ThreadExecution.model_validate_json(row.execution_json).execution_id != value.execution_id
            ):
                raise StoreIntegrityError(
                    "Run identity does not match the saved execution.", code="thread_run_identity_conflict"
                )
            # Another App may have advanced the Thread's head. Its admission cannot
            # erase the outcome of a Run whose task identity was already published.
            row.execution_json = snapshot
            row.schedule_origin_json = value.schedule_origin.model_dump_json() if value.schedule_origin else None
            row.output_json = output.model_dump_json() if output is not None else None
            return True

        return await write_transaction(self._sessions, persist)

    async def retained_schedule_execution(self, thread_id: str, receipt_id: str) -> ThreadExecution | None:
        async with short_session(self._sessions) as session:
            value = await session.scalar(
                select(ThreadRunRecord.execution_json).where(
                    ThreadRunRecord.thread_id == thread_id,
                    ThreadRunRecord.schedule_origin_json.is_not(None),
                    func.json_extract(ThreadRunRecord.execution_json, "$.execution_id") == receipt_id,
                )
            )
            return ThreadExecution.model_validate_json(value) if value is not None else None

    async def retained_run(self, run_id: str) -> RetainedThreadRun | None:
        async with short_session(self._sessions) as session:
            row = await session.get(ThreadRunRecord, run_id)
            if row is None:
                return None
            return RetainedThreadRun(
                thread_id=row.thread_id,
                execution=ThreadExecution.model_validate_json(row.execution_json),
                output=ThreadRunOutput.model_validate_json(row.output_json) if row.output_json is not None else None,
            )

    async def get(self, thread_id: str) -> Thread | None:
        async with short_session(self._sessions) as session:
            row = (
                await session.execute(
                    select(ThreadRecord, ThreadConfigurationRecord)
                    .outerjoin(
                        ThreadConfigurationRecord,
                        ThreadConfigurationRecord.thread_id == ThreadRecord.thread_id,
                    )
                    .where(ThreadRecord.thread_id == thread_id)
                )
            ).one_or_none()
            if row is None:
                return None
            record, configuration = row
            if configuration is None:
                raise StoreIntegrityError("Thread configuration is missing.", code="thread_configuration_missing")
            return _thread_value(record, _configuration_value(configuration))

    async def get_with_roles(self, thread_id: str) -> tuple[Thread, str | None, Coordinator | None, int] | None:
        async with short_session(self._sessions) as session:
            row = (
                await session.execute(
                    select(
                        ThreadRecord,
                        ThreadConfigurationRecord,
                        CoordinatorWorkerRecord.coordinator_thread_id,
                        CoordinatorRecord,
                        _unarchived_worker_count(),
                    )
                    .outerjoin(
                        ThreadConfigurationRecord,
                        ThreadConfigurationRecord.thread_id == ThreadRecord.thread_id,
                    )
                    .outerjoin(
                        CoordinatorWorkerRecord,
                        CoordinatorWorkerRecord.worker_thread_id == ThreadRecord.thread_id,
                    )
                    .outerjoin(
                        CoordinatorRecord,
                        CoordinatorRecord.thread_id == ThreadRecord.thread_id,
                    )
                    .where(ThreadRecord.thread_id == thread_id)
                )
            ).one_or_none()
            if row is None:
                return None
            record, configuration, owner_id, coordinator_record, worker_count = row
            if configuration is None:
                raise StoreIntegrityError("Thread configuration is missing.", code="thread_configuration_missing")
            thread = _thread_value(record, _configuration_value(configuration))
            coordinator = (
                Coordinator(thread_id=coordinator_record.thread_id, auto_followup=coordinator_record.auto_followup)
                if coordinator_record is not None
                else None
            )
            return thread, owner_id, coordinator, worker_count

    async def delete(
        self,
        thread_id: str,
        *,
        expected_version: int,
        active_execution_ids: frozenset[str],
        busy_thread_ids: frozenset[str],
        delete_workers: bool = False,
        workers_digest: str | None = None,
        fenced_worker_ids: frozenset[str] = frozenset(),
        retention: tuple[RetentionSweep, RetentionPlan] | None = None,
    ) -> DeletedThreadFamily:
        """Remove one root family (and confirmed Coordinator workers) atomically."""

        def persist(session: Session) -> DeletedThreadFamily:
            if retention is not None:
                sweep, plan = retention
                sweep.require_plan(session, plan, busy=busy_thread_ids, active_children=active_execution_ids)
            root = session.get(ThreadRecord, thread_id)
            if root is None:
                raise StoreConflictError("Thread does not exist.", code="thread_not_found")
            if root.metadata_version != expected_version:
                raise StoreConflictError(
                    "The chat changed. Review it before deleting.", code="thread_metadata_conflict"
                )
            worker_ids = tuple(
                sorted(
                    session.scalars(
                        select(CoordinatorWorkerRecord.worker_thread_id).where(
                            CoordinatorWorkerRecord.coordinator_thread_id == thread_id
                        )
                    )
                )
            )
            if worker_ids and not delete_workers:
                raise StoreConflictError(
                    "Delete this Coordinator's worker chats first.", code="thread_workers_conflict"
                )
            if delete_workers and (
                workers_digest != canonical_digest(worker_ids) or frozenset(worker_ids) != fenced_worker_ids
            ):
                raise StoreConflictError(
                    "This Coordinator's worker chats changed. Review them before deleting.",
                    code="thread_workers_conflict",
                )
            root_ids = (thread_id, *worker_ids)
            thread_ids = tuple(_family_members(session, root_ids))
            all_executions: list[ChildExecutionRecord] = []
            retained_work: str | None = None
            for offset in range(0, len(thread_ids), 500):
                chunk = thread_ids[offset : offset + 500]
                all_executions.extend(
                    session.scalars(select(ChildExecutionRecord).where(ChildExecutionRecord.child_thread_id.in_(chunk)))
                )
                if retained_work is None:
                    retained_work = session.scalar(
                        select(ToolExecutionHeadRecord.execution_id)
                        .where(
                            ToolExecutionHeadRecord.thread_id.in_(chunk),
                            ToolExecutionHeadRecord.terminal.is_(False),
                        )
                        .limit(1)
                    )
            executions = tuple(sorted(all_executions, key=lambda item: item.segment_index, reverse=True))
            if (
                retained_work is not None
                or busy_thread_ids.intersection(thread_ids)
                or any(execution.execution_id in active_execution_ids for execution in executions)
            ):
                raise StoreConflictError(
                    "Wait for active worker chats, subagents, and tools to finish before deleting."
                    if worker_ids
                    else "Wait for this chat's subagents and tools to finish before deleting it.",
                    code="thread_run_active",
                )
            # Resumed segments RESTRICT deletion of their predecessors. Delete
            # the newest segment first, before Thread FK cascades run.
            for execution in executions:
                session.execute(
                    delete(ChildExecutionRecord).where(ChildExecutionRecord.execution_id == execution.execution_id)
                )
            detached_drafts: list[str] = []
            now = datetime.now(UTC)
            for offset in range(0, len(thread_ids), 500):
                chunk = thread_ids[offset : offset + 500]
                detached_drafts.extend(
                    session.scalars(
                        update(WebuiNewDraftRecord)
                        .where(
                            WebuiNewDraftRecord.coordinator_thread_id.in_(chunk),
                            WebuiNewDraftRecord.converted_thread_id.is_(None),
                            WebuiNewDraftRecord.discarded_at.is_(None),
                        )
                        .values(
                            coordinator_thread_id=None,
                            config_version=WebuiNewDraftRecord.config_version + 1,
                            updated_at=now,
                        )
                        .returning(WebuiNewDraftRecord.draft_id)
                    )
                )
                session.execute(delete(CompactionRecord).where(CompactionRecord.thread_id.in_(chunk)))
                session.execute(delete(ToolExecutionHeadRecord).where(ToolExecutionHeadRecord.thread_id.in_(chunk)))
                session.execute(
                    delete(ShareGrantRecord).where(
                        ShareGrantRecord.scope == "thread", ShareGrantRecord.target_id.in_(chunk)
                    )
                )
            if worker_ids:
                session.execute(
                    delete(CoordinatorWorkerRecord).where(CoordinatorWorkerRecord.coordinator_thread_id == thread_id)
                )
            session.execute(delete(CoordinatorRecord).where(CoordinatorRecord.thread_id == thread_id))
            # Commit deletion evidence with the removal, never infer it from a
            # missing row: a fork publishes its checkpoint before creating one.
            session.add_all(DeletedThreadRecord(thread_id=identity) for identity in thread_ids)
            for offset in range(0, len(root_ids), 500):
                session.execute(delete(ThreadRecord).where(ThreadRecord.thread_id.in_(root_ids[offset : offset + 500])))
            return DeletedThreadFamily(thread_ids, tuple(detached_drafts))

        return await write_transaction(self._sessions, persist)

    async def memory_thread(self, scope: str) -> Thread | None:
        async with short_session(self._sessions) as session:
            thread_id = await session.scalar(select(ThreadRecord.thread_id).where(ThreadRecord.memory_scope == scope))
        return None if thread_id is None else await self.get(thread_id)

    async def list(
        self,
        *,
        memory: bool = False,
        query: str | None = None,
        project_id: str | None = None,
        include_children: bool = False,
        projectless: bool = False,
        include_archived: bool = False,
        archived_only: bool = False,
        starred: bool | None = None,
        pinned: bool | None = None,
        unread: bool | None = None,
        project_ids: tuple[str, ...] | None = None,
        sort: Literal["updated", "activity", "touched", "pinned"] = "updated",
        thread_ids: tuple[str, ...] | None = None,
        exclude_thread_ids: tuple[str, ...] = (),
        pending_only: bool | None = None,
        waiting_ids: tuple[str, ...] = (),
        include_hidden: bool = False,
        exclude_bot: bool = False,
        exclude_app_threads: bool = False,
        app_id: str | None = None,
        coordinator_thread_id: str | None = None,
        independent_only: bool = False,
        before: tuple[datetime, str] | None = None,
        limit: int = 20,
        count: Literal["filtered", "unpartitioned", "none"] = "filtered",
        cache_activity: bool = False,
    ) -> tuple[tuple[Thread, ...], int]:
        if not 1 <= limit <= 101:
            raise ValueError("Thread page is outside supported bounds")
        if before is not None and (not before[1] or before[0].tzinfo is None or before[0].utcoffset() is None):
            raise ValueError("Thread page cursor is invalid")
        if sum((project_id is not None, project_ids is not None, projectless)) > 1:
            raise ValueError("Choose only one Project filter")
        order_time = {
            "updated": ThreadRecord.updated_at,
            "activity": func.coalesce(ThreadRecord.activity_at, ThreadRecord.created_at),
            "touched": func.coalesce(ThreadRecord.touched_at, ThreadRecord.created_at),
            "pinned": ThreadRecord.pinned_at,
        }[sort]
        ordered_roots = (
            sort == "touched"
            and not memory
            and not include_children
            and thread_ids is None
            and not unread
            and pinned is not True
        )
        pinned_roots = (
            sort == "pinned"
            and pinned is True
            and not memory
            and not include_children
            and not include_archived
            and not archived_only
            and thread_ids is None
            and not unread
        )
        async with short_session(self._sessions) as session:
            by_project = project_id is not None or project_ids is not None or projectless
            configuration_join = ThreadConfigurationRecord.thread_id == ThreadRecord.thread_id
            statement = select(ThreadRecord, ThreadConfigurationRecord).join(
                ThreadConfigurationRecord, configuration_join, isouter=not by_project
            )
            count_statement = select(func.count()).select_from(ThreadRecord)
            if by_project:
                count_statement = count_statement.join(ThreadConfigurationRecord, configuration_join)
            # Unary + preserves IS NULL while excluding the broad scope indexes.
            root_memory_scope = literal_column("+thread.memory_scope").is_(None)
            root_parent_scope = literal_column("+thread.parent_thread_id").is_(None)
            explicit_ids = thread_ids is not None and not memory
            if memory:
                scope = [ThreadRecord.memory_scope.is_not(None)]
            else:
                scope = [root_memory_scope if explicit_ids else ThreadRecord.memory_scope.is_(None)]
            if not include_children:
                scope.append(root_parent_scope if explicit_ids else ThreadRecord.parent_thread_id.is_(None))
            predicates: list[ColumnElement[bool]] = []
            if not include_hidden:
                predicates.append(ThreadRecord.hidden.is_(False))
            if exclude_bot:
                predicates.append(ThreadRecord.thread_id != BOT_THREAD_ID)
            if exclude_app_threads:
                predicates.append(ThreadRecord.app_id.is_(None))
            if app_id is not None:
                predicates.append(ThreadRecord.app_id == app_id)
            workers = select(CoordinatorWorkerRecord.worker_thread_id)
            coordinator_workers = (
                workers.where(CoordinatorWorkerRecord.coordinator_thread_id == coordinator_thread_id)
                if coordinator_thread_id is not None
                else None
            )
            if independent_only:
                predicates.extend((ThreadRecord.thread_id.not_in(workers),))
            if thread_ids is not None:
                predicates.append(ThreadRecord.thread_id.in_(thread_ids))
            if project_id is not None:
                predicates.append(ThreadConfigurationRecord.project_id == project_id)
            if project_ids is not None:
                predicates.append(ThreadConfigurationRecord.project_id.in_(project_ids))
            if projectless:
                predicates.append(ThreadConfigurationRecord.project_id.is_(None))
            if archived_only:
                predicates.append(ThreadRecord.archived.is_(True))
            elif not include_archived:
                predicates.append(ThreadRecord.archived.is_(False))
            if pinned is True:
                predicates.append(ThreadRecord.pinned_at.is_not(None))
            elif pinned is False:
                predicates.append(ThreadRecord.pinned_at.is_(None))
            if unread is True:
                predicates.append(ThreadRecord.unread == True)  # noqa: E712 - literal matches the partial index
                predicates.append(ThreadRecord.thread_id.not_in(workers))
            elif unread is False:
                predicates.append(or_(ThreadRecord.unread == False, ThreadRecord.thread_id.in_(workers)))  # noqa: E712
            normalized = None if query is None else query.strip().casefold()
            if normalized:
                pattern = f"%{_escape_like(normalized)}%"
                predicates.append(ThreadRecord.search_text.like(pattern, escape="\\"))
            # Activity partitions are exhaustive: its recent page counts the common scope once.
            partition = []
            if starred is not None:
                partition.append(ThreadRecord.starred.is_(starred))
            if exclude_thread_ids:
                partition.append(ThreadRecord.thread_id.not_in(exclude_thread_ids))
            if pending_only is not None:
                # In the normal sidebar scope this subquery uses ix_thread_unread.
                unread_ids = select(ThreadRecord.thread_id).where(ThreadRecord.unread == True)  # noqa: E712
                if not (include_archived or archived_only or include_hidden):
                    unread_ids = unread_ids.where(
                        ThreadRecord.memory_scope.is_(None),
                        ThreadRecord.parent_thread_id.is_(None),
                        ThreadRecord.archived.is_(False),
                        ThreadRecord.hidden.is_(False),
                    )
                attention = or_(
                    ThreadRecord.thread_id.in_(waiting_ids),
                    ThreadRecord.thread_id.in_(unread_ids),
                    func.coalesce(func.json_extract(ThreadRecord.last_execution_json, "$.status"), "").in_(
                        # An attempt without local activity or a terminal outcome projects as unknown.
                        ("failed", "unknown", "preparing", "running")
                    ),
                )
                partition.append(attention if pending_only else ~attention)
            ordered_scope = [root_memory_scope, root_parent_scope] if (ordered_roots or pinned_roots) else scope
            count_scope = [root_memory_scope, root_parent_scope] if pinned_roots else scope
            statement = statement.where(*ordered_scope, *predicates, *partition)
            count_statement = count_statement.where(
                *count_scope, *predicates, *(partition if count == "filtered" else ())
            )
            if coordinator_workers is not None:
                membership = ThreadRecord.thread_id.in_(coordinator_workers)
                count_statement = count_statement.where(membership)
                statement = statement.where(
                    coordinator_workers.where(
                        CoordinatorWorkerRecord.worker_thread_id == ThreadRecord.thread_id
                    ).exists()
                    if ordered_roots
                    else membership
                )
            if before is not None:
                before_updated_at, before_thread_id = before
                statement = statement.where(
                    # Expose the timestamp range to the expression index. The
                    # second predicate resolves the equal-time tie by Thread ID.
                    order_time <= before_updated_at,
                    or_(
                        order_time < before_updated_at,
                        and_(
                            order_time == before_updated_at,
                            ThreadRecord.thread_id < before_thread_id,
                        ),
                    ),
                )
            statement = statement.order_by(order_time.desc(), ThreadRecord.thread_id.desc()).limit(limit)
            values: list[Thread] = []
            if cache_activity:
                records = await session.execute(
                    statement.with_only_columns(
                        *_ACTIVITY_THREAD_COLUMNS, *_ACTIVITY_CONFIGURATION_COLUMNS, maintain_column_froms=True
                    )
                )
                values.extend(self._activity_thread(tuple(row)) for row in records)
            else:
                for record, configuration in await session.execute(
                    statement.options(
                        defer(ThreadRecord.search_text, raiseload=True),
                        defer(ThreadRecord.external_context_json, raiseload=True),
                        defer(ThreadRecord.acp_state_json, raiseload=True),
                    )
                ):
                    if configuration is None:
                        raise StoreIntegrityError(
                            "Thread configuration is missing.", code="thread_configuration_missing"
                        )
                    values.append(_thread_value(record, _configuration_value(configuration)))
            total = 0 if count == "none" else int((await session.execute(count_statement)).scalar_one())
            return tuple(values), total

    async def update_configuration(
        self,
        *,
        thread_id: str,
        expected_version: int,
        replacement: ThreadConfiguration,
        updated_at: datetime | None = None,
    ) -> Thread:
        if replacement.version != expected_version + 1:
            raise ValueError("replacement configuration version must increment by one")
        now = _utc(updated_at)

        def persist(session: Session) -> Thread:
            record = session.get(ThreadRecord, thread_id)
            configuration = session.get(ThreadConfigurationRecord, thread_id)
            if record is None or configuration is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")
            if configuration.version != expected_version:
                _conflict("thread_configuration_conflict", expected_version, configuration.version)
            binding = session.scalar(select(CoordinatorRecord).where(CoordinatorRecord.thread_id == thread_id))
            if binding is not None and replacement.project_id != configuration.project_id:
                raise StoreConflictError(
                    "A Coordinator cannot move to another Project.", code="coordinator_project_locked"
                )
            worker = session.get(CoordinatorWorkerRecord, thread_id)
            if worker is not None and replacement.project_id != configuration.project_id:
                raise StoreConflictError(
                    "A Coordinator worker cannot move to another Project.", code="coordinator_worker_project_locked"
                )
            _validate_directory_owner(
                replacement,
                parent_thread_id=record.parent_thread_id,
                coordinator_thread_id=worker.coordinator_thread_id if worker is not None else None,
            )
            previous = _configuration_value(configuration)
            if (
                previous.directory_values() != replacement.directory_values()
                or previous.project_id != replacement.project_id
                or previous.environment_profile_id != replacement.environment_profile_id
                or previous.working_directory_mode != replacement.working_directory_mode
            ):
                record.git_branch_snapshot = None
            _assign_configuration(configuration, replacement)
            record.updated_at = now
            session.flush()
            return _thread_value(record, replacement)

        return await write_transaction(self._sessions, persist)

    async def set_acp_title(self, thread_id: str, title: str) -> bool:
        def persist(session: Session) -> bool:
            record = session.get(ThreadRecord, thread_id)
            if record is None or record.acp_state_json is None or record.title == title:
                return False
            state = json.loads(record.acp_state_json)
            if record.title is not None and record.title != state.get("peer_title"):
                return False
            state["peer_title"] = title
            record.acp_state_json = json.dumps(state)
            record.title = title
            record.search_text = _search_text(record)
            record.metadata_version += 1
            return True

        return await write_transaction(self._sessions, persist)

    async def update_metadata(
        self,
        *,
        thread_id: str,
        expected_version: int,
        title: str | None,
        archived: bool,
        starred: bool | None = None,
        pinned: bool | None = None,
        hidden: bool | None = None,
        updated_at: datetime | None = None,
    ) -> Thread:
        now = _utc(updated_at)

        def persist(session: Session) -> Thread:
            record = session.get(ThreadRecord, thread_id)
            configuration = session.get(ThreadConfigurationRecord, thread_id)
            if record is None or configuration is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")
            if record.metadata_version != expected_version:
                _conflict("thread_metadata_conflict", expected_version, record.metadata_version)
            selected_starred = record.starred if starred is None else starred
            selected_pinned = (record.pinned_at is not None) if pinned is None else pinned
            if hidden is not None and record.app_id is None:
                raise StoreConflictError("Visibility is available only for App Threads.", code="app_thread_required")
            selected_hidden = record.hidden if hidden is None else hidden
            if (
                record.title == title
                and record.archived is archived
                and record.hidden is selected_hidden
                and record.starred is selected_starred
                and (record.pinned_at is not None) is selected_pinned
            ):
                return _thread_value(record, _configuration_value(configuration))
            record.metadata_version += 1
            record.title = title
            record.search_text = _search_text(record)
            _set_archived(record, archived, now)
            if archived:
                session.execute(
                    update(ScheduleRecord)
                    .where(ScheduleRecord.target_thread_id == thread_id, ScheduleRecord.status == "enabled")
                    .values(
                        status="paused", reason="target_archived", updated_at=now, version=ScheduleRecord.version + 1
                    )
                )
            record.starred = selected_starred
            record.hidden = selected_hidden
            if pinned is True and record.pinned_at is None:
                record.pinned_at = now
            elif pinned is False:
                record.pinned_at = None
            record.updated_at = now
            session.flush()
            return _thread_value(record, _configuration_value(configuration))

        return await write_transaction(self._sessions, persist)

    async def mark_unread(self, thread_id: str) -> None:
        # A new manual intent fences acknowledgements already in flight, even
        # when the previous generation was also unread. No history is appended.
        workers = select(CoordinatorWorkerRecord.worker_thread_id)

        def persist(session: Session) -> None:
            session.execute(
                update(ThreadRecord)
                .where(
                    ThreadRecord.thread_id == thread_id,
                    ThreadRecord.parent_thread_id.is_(None),
                    ThreadRecord.memory_scope.is_(None),
                    ThreadRecord.hidden.is_(False),
                    ThreadRecord.thread_id.not_in(workers),
                )
                .values(unread=True, read_state_version=ThreadRecord.read_state_version + 1)
            )

        await write_transaction(self._sessions, persist)

    async def acknowledge_read(self, receipts: tuple[ThreadReadReceipt, ...]) -> tuple[str, ...]:
        if not 1 <= len(receipts) <= 100:
            raise ValueError("Read acknowledgement is outside supported bounds")
        workers = select(CoordinatorWorkerRecord.worker_thread_id)
        predicate = and_(
            ThreadRecord.unread == True,  # noqa: E712 - literal matches the partial index
            ThreadRecord.parent_thread_id.is_(None),
            ThreadRecord.memory_scope.is_(None),
            ThreadRecord.hidden.is_(False),
            ThreadRecord.thread_id.not_in(workers),
            or_(
                *(
                    and_(
                        ThreadRecord.thread_id == receipt.thread_id,
                        ThreadRecord.read_state_version == receipt.read_state_version,
                        ThreadRecord.completion_version == receipt.completion_version,
                    )
                    for receipt in receipts
                )
            ),
        )
        # Most visibility reports are duplicates. Avoid writer admission and
        # BEGIN IMMEDIATE entirely when no observed generation can change.
        async with short_session(self._sessions) as session:
            eligible = await session.scalar(select(ThreadRecord.thread_id).where(predicate).limit(1))
        if eligible is None:
            return ()

        def persist(session: Session) -> tuple[str, ...]:
            return tuple(
                session.scalars(
                    update(ThreadRecord)
                    .where(predicate)
                    .values(unread=False, read_state_version=ThreadRecord.read_state_version + 1)
                    .returning(ThreadRecord.thread_id)
                )
            )

        return await write_transaction(self._sessions, persist)

    async def read_models(self, thread_ids: tuple[str, ...]) -> dict[str, ThreadReadModel]:
        if not thread_ids:
            return {}
        async with short_session(self._sessions) as session:
            records = (await session.scalars(select(ThreadRecord).where(ThreadRecord.thread_id.in_(thread_ids)))).all()
            return {record.thread_id: value for record in records if (value := _read_model(record)) is not None}

    async def missing_read_models(self, *, after: str = "", limit: int = 16) -> tuple[tuple[str, ObjectRef], ...]:
        """Keyset batch for restart_coordinator, including heads advanced by older writers."""
        async with short_session(self._sessions) as session:
            records = await session.scalars(
                select(ThreadRecord)
                .where(
                    ThreadRecord.thread_id > after,
                    ThreadRecord.continuation_digest.is_not(None),
                    or_(
                        ThreadRecord.read_model_json.is_(None),
                        ThreadRecord.read_model_digest.is_distinct_from(ThreadRecord.continuation_digest),
                        ThreadRecord.read_model_schema_version.is_distinct_from(
                            ThreadRecord.continuation_schema_version
                        ),
                    ),
                )
                .order_by(ThreadRecord.thread_id)
                .limit(limit)
            )
            return tuple(
                (record.thread_id, ref) for record in records if (ref := _continuation_ref(record)) is not None
            )

    async def repair_read_model(self, thread_id: str, reference: ObjectRef, value: ThreadReadModel) -> bool:
        """Select derived data only if the head still matches; never change recency."""
        serialized = value.model_dump_json()

        def persist(session: Session) -> bool:
            result = session.execute(
                update(ThreadRecord)
                .where(
                    ThreadRecord.thread_id == thread_id,
                    ThreadRecord.continuation_digest == reference.logical_digest,
                    ThreadRecord.continuation_schema_version == reference.object_schema_version,
                )
                .values(
                    read_model_digest=reference.logical_digest,
                    read_model_schema_version=reference.object_schema_version,
                    read_model_json=serialized,
                )
                .returning(ThreadRecord.thread_id)
            )
            return result.scalar_one_or_none() is not None

        return await write_transaction(self._sessions, persist)

    async def project_recency(self, *, include_archived: bool = False) -> dict[str, datetime]:
        async with short_session(self._sessions) as session:
            rows = await session.execute(
                select(
                    ThreadConfigurationRecord.project_id,
                    func.max(ThreadRecord.updated_at),
                )
                .join(ThreadRecord, ThreadRecord.thread_id == ThreadConfigurationRecord.thread_id)
                .where(ThreadRecord.memory_scope.is_(None), ThreadRecord.hidden.is_(False))
                .where(true() if include_archived else ThreadRecord.archived.is_(False))
                .group_by(ThreadConfigurationRecord.project_id)
            )
            return {
                project_id: updated_at
                for project_id, updated_at in rows
                if project_id is not None and updated_at is not None
            }

    async def select_continuation(
        self,
        *,
        thread_id: str,
        expected: ObjectRef | None,
        replacement: ObjectRef,
        completed_run_id: str | None = None,
        read_model: ThreadReadModel,
        excerpt: ConversationExcerpt | None = None,
        activity_changed: bool = True,
        updated_at: datetime | None = None,
        clear_compaction: bool = False,
        clear_external: bool = False,
        clear_acp_state: bool = False,
        acp_state_json: str | None = None,
        edit_source: Thread | None = None,
        edit_prompt: tuple[ThreadExecution, SubmittedPrompt] | None = None,
        execution_id: str | None = None,
        input_committed: bool = False,
        input_may_have_dispatched: bool = False,
        compaction_settlement: CompactionSettlement | None = None,
        tool_completions: tuple[str, ...] = (),
    ) -> Thread:
        _require_kind(replacement, ObjectKind.continuation)
        serialized = read_model.model_dump_json()
        now = _utc(updated_at)

        def persist(session: Session) -> Thread:
            record = session.get(ThreadRecord, thread_id)
            configuration = session.get(ThreadConfigurationRecord, thread_id)
            if record is None or configuration is None:
                raise StoreIntegrityError("Thread does not exist.", code="thread_missing")
            actual = _continuation_ref(record)
            if actual != expected:
                _conflict(
                    "thread_continuation_conflict",
                    None if expected is None else expected.logical_digest,
                    None if actual is None else actual.logical_digest,
                )
            if edit_source is not None:
                previous_execution = (
                    ThreadExecution.model_validate_json(record.last_execution_json)
                    if record.last_execution_json is not None
                    else None
                )
                if (
                    record.archived
                    or configuration.version != edit_source.configuration.version
                    or previous_execution != edit_source.last_execution
                    or session.get(CoordinatorRecord, thread_id) is not None
                    or session.get(CoordinatorWorkerRecord, thread_id) is not None
                ):
                    raise StoreConflictError(
                        "Conversation history changed. Reopen the message.", code="thread_branch_stale"
                    )
            settle_compaction(session, thread_id, settlement=compaction_settlement, clear=clear_compaction)
            from .tool_executions import consume_completions, supersede_external

            consume_completions(session, thread_id, tool_completions)
            if clear_external:
                supersede_external(session, thread_id)
            if clear_acp_state:
                record.acp_state_json = acp_state_json
            if edit_source is not None:
                record.history_revision += 1
                record.completion_run_id = None
                record.completion_digest = None
                record.completed_at = None
                record.last_execution_json = None
            if edit_prompt is not None:
                if edit_source is None:
                    raise ValueError("An edited prompt requires a history rewind.")
                execution, prompt = edit_prompt
                _store_pending_prompt(
                    session,
                    record,
                    execution.execution_id,
                    execution.model_dump_json(),
                    replacement.logical_digest,
                    prompt.model_dump_json(),
                )
            elif clear_compaction or clear_acp_state or edit_source is not None or execution_id is not None:
                pending = session.get(ThreadPendingPromptRecord, thread_id)
                if pending is not None:
                    if clear_compaction or clear_acp_state or edit_source is not None:
                        session.delete(pending)
                    elif pending.execution_id == execution_id:
                        if input_committed:
                            session.delete(pending)
                        else:
                            pending.context_id = replacement.logical_digest
                            if input_may_have_dispatched:
                                _set_prompt_dispatch(pending, uncertain=True)
            record.continuation_schema_version = replacement.object_schema_version
            record.continuation_digest = replacement.logical_digest
            record.read_model_digest = replacement.logical_digest
            record.read_model_schema_version = replacement.object_schema_version
            record.read_model_json = serialized
            if completed_run_id is not None:
                if record.parent_thread_id is not None:
                    raise ValueError("Only root Threads have completion markers")
                if record.completion_run_id != completed_run_id:
                    record.completion_version += 1
                    # Bot publications own its unread revision independently of
                    # execution completion, including messages sent before failure.
                    # Coordinator workers retain completion markers without
                    # participating in shared unread state.
                    if (
                        record.memory_scope is None
                        and record.thread_id != BOT_THREAD_ID
                        and record.schedule_id is None
                        and session.get(CoordinatorWorkerRecord, thread_id) is None
                    ):
                        record.unread = True
                        record.read_state_version += 1
                    record.completion_run_id = completed_run_id
                    record.completion_digest = replacement.logical_digest
                    record.completed_at = now
            if excerpt is not None:
                record.first_input = excerpt.first_input
                record.latest_input = excerpt.latest_input
                record.latest_reply = excerpt.latest_reply
                record.reply_kind = excerpt.reply_kind
            record.search_text = _search_text(record)
            if activity_changed:
                record.activity_at = now
            record.updated_at = now
            session.flush()
            return _thread_value(record, _configuration_value(configuration))

        return await write_transaction(self._sessions, persist)


class ChildExecutionRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def create(
        self,
        *,
        execution_id: str,
        parent_thread_id: str,
        child_thread_id: str,
        child_run_id: str,
        run_composition: ObjectRef,
        created_at: datetime | None = None,
    ) -> ChildExecutionHead:
        _require_kind(run_composition, ObjectKind.run_composition)
        now = _utc(created_at)

        def persist(session: Session) -> ChildExecutionHead:
            child = session.get(ThreadRecord, child_thread_id)
            if child is None or child.parent_thread_id != parent_thread_id:
                raise StoreIntegrityError("Child Thread relationship is invalid.", code="child_parent_scope_mismatch")
            record = ChildExecutionRecord(
                execution_id=execution_id,
                parent_thread_id=parent_thread_id,
                child_thread_id=child_thread_id,
                child_run_id=child_run_id,
                segment_index=0,
                run_composition_schema_version=run_composition.object_schema_version,
                run_composition_digest=run_composition.logical_digest,
                status="running",
                selected_checkpoint_schema_version=None,
                selected_checkpoint_digest=None,
                resumed_from=None,
                failure_json=None,
                created_at=now,
                updated_at=now,
                completed_at=None,
            )
            session.add(record)
            session.flush()
            return _child_value(record)

        return await write_transaction(self._sessions, persist)

    async def resume(
        self,
        *,
        previous_execution_id: str,
        execution_id: str,
        child_run_id: str,
        run_composition: ObjectRef,
        restart_batch_id: str | None = None,
        automatic_completion: ChildCompletionGuard | None = None,
        created_at: datetime | None = None,
    ) -> ChildExecutionHead:
        _require_kind(run_composition, ObjectKind.run_composition)
        now = _utc(created_at)

        def persist(session: Session) -> ChildExecutionHead:
            previous = session.get(ChildExecutionRecord, previous_execution_id)
            if previous is None:
                raise StoreIntegrityError("Previous child execution does not exist.", code="child_execution_missing")
            if previous.outcome_json is not None:
                raise StoreConflictError("The child execution detail has expired.", code="subagent_detail_expired")
            if automatic_completion is not None:
                child = session.get(ThreadRecord, previous.child_thread_id)
                if child is None or child.archived:
                    raise StoreIntegrityError("The child Thread is unavailable.", code="child_execution_not_resumable")
                parent = session.get(ThreadRecord, previous.parent_thread_id)
                parent_config = session.get(ThreadConfigurationRecord, previous.parent_thread_id)
                child_config = session.get(ThreadConfigurationRecord, previous.child_thread_id)
                source = session.get(CurrentConfigurationRecord, 1)
                coordinator_version = None
                if automatic_completion.coordinator_configuration_version is not None:
                    owner = session.get(CoordinatorWorkerRecord, previous.parent_thread_id)
                    if owner is not None:
                        owner_config = session.get(ThreadConfigurationRecord, owner.coordinator_thread_id)
                        coordinator_version = owner_config.version if owner_config is not None else None
                if (
                    parent is None
                    or parent.archived
                    or parent_config is None
                    or parent_config.version != automatic_completion.parent_configuration_version
                    or child_config is None
                    or child_config.version != automatic_completion.child_configuration_version
                    or coordinator_version != automatic_completion.coordinator_configuration_version
                    or source is None
                    or source.generation_digest != automatic_completion.generation_digest
                ):
                    raise StoreConflictError(
                        "Child completion authority changed during preparation.",
                        code="tool_completion_authority_changed",
                    )
            successor = session.scalar(
                select(ChildExecutionRecord.execution_id).where(
                    ChildExecutionRecord.resumed_from == previous_execution_id
                )
            )
            planned = False
            if restart_batch_id is not None:
                from a13n_harness_ui.restart_models import RestartBatch

                record_batch = session.get(PlannedRestartRecord, 1)
                batch = None if record_batch is None else RestartBatch.model_validate_json(record_batch.payload)
                planned = (
                    batch is not None
                    and batch.state == "consumed"
                    and batch.batch_id == restart_batch_id
                    and any(
                        item.execution_id == previous_execution_id
                        and item.checkpoint.logical_digest == previous.selected_checkpoint_digest
                        and item.composition == run_composition
                        for item in batch.items
                    )
                )
                if not planned or successor is not None:
                    raise StoreIntegrityError(
                        "The child update handoff is stale or already used.", code="restart_conflict"
                    )
            elif successor is not None:
                raise StoreConflictError(
                    f"Child execution {previous_execution_id} has already been resumed as {successor}. "
                    "Use that execution ID for further inspection or continuation.",
                    code="child_execution_already_resumed",
                )
            if (previous.status != "succeeded" and not planned) or previous.selected_checkpoint_digest is None:
                raise StoreIntegrityError(
                    "Previous child execution is not resumable.", code="child_execution_not_resumable"
                )
            record = ChildExecutionRecord(
                execution_id=execution_id,
                parent_thread_id=previous.parent_thread_id,
                child_thread_id=previous.child_thread_id,
                child_run_id=child_run_id,
                segment_index=previous.segment_index + 1,
                run_composition_schema_version=run_composition.object_schema_version,
                run_composition_digest=run_composition.logical_digest,
                status="running",
                selected_checkpoint_schema_version=None,
                selected_checkpoint_digest=None,
                resumed_from=previous.execution_id,
                failure_json=None,
                created_at=now,
                updated_at=now,
                completed_at=None,
            )
            if planned:
                previous.failure_json = SafeFailure(
                    code="planned_update",
                    message=f"Continued after a planned update as {execution_id} (Run {child_run_id}).",
                ).model_dump_json()
                previous.updated_at = now
            session.add(record)
            session.flush()
            return _child_value(record)

        return await write_transaction(self._sessions, persist)

    async def get(self, execution_id: str) -> ChildExecutionHead | None:
        async with short_session(self._sessions) as session:
            record = await session.get(ChildExecutionRecord, execution_id)
            return None if record is None else _child_value(record)

    async def attention_for_parent(self, parent_thread_id: str, *, limit: int = 21) -> tuple[ChildExecutionHead, ...]:
        async with short_session(self._sessions) as session:
            rows = (
                await session.execute(
                    select(ChildExecutionRecord)
                    .where(ChildExecutionRecord.parent_thread_id == parent_thread_id)
                    .order_by(
                        (ChildExecutionRecord.status == "running").desc(),
                        ChildExecutionRecord.created_at.desc(),
                        ChildExecutionRecord.execution_id.desc(),
                    )
                    .limit(limit)
                )
            ).scalars()
            return tuple(_child_value(row) for row in rows)

    async def list_for_parent(
        self,
        parent_thread_id: str,
        *,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[tuple[ChildExecutionHead, ...], int]:
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("child execution page is outside supported bounds")
        predicate = ChildExecutionRecord.parent_thread_id == parent_thread_id
        async with short_session(self._sessions) as session:
            rows = (
                await session.execute(
                    select(ChildExecutionRecord)
                    .where(predicate)
                    .order_by(ChildExecutionRecord.created_at, ChildExecutionRecord.execution_id)
                    .offset(offset)
                    .limit(limit)
                )
            ).scalars()
            total = int(
                (
                    await session.execute(select(func.count()).select_from(ChildExecutionRecord).where(predicate))
                ).scalar_one()
            )
            return tuple(_child_value(row) for row in rows), total

    async def page_for_parent(
        self,
        parent_thread_id: str,
        *,
        after: tuple[datetime, str] | None = None,
        limit: int = 20,
    ) -> tuple[tuple[ChildExecutionHead, ...], int]:
        if not 1 <= limit <= 101:
            raise ValueError("child execution page is outside supported bounds")
        predicate = ChildExecutionRecord.parent_thread_id == parent_thread_id
        statement = select(ChildExecutionRecord).where(predicate)
        if after is not None:
            after_created_at, after_execution_id = after
            if not after_execution_id or after_created_at.tzinfo is None or after_created_at.utcoffset() is None:
                raise ValueError("child execution cursor is invalid")
            statement = statement.where(
                or_(
                    ChildExecutionRecord.created_at > after_created_at,
                    and_(
                        ChildExecutionRecord.created_at == after_created_at,
                        ChildExecutionRecord.execution_id > after_execution_id,
                    ),
                )
            )
        async with short_session(self._sessions) as session:
            rows = tuple(
                (
                    await session.execute(
                        statement.order_by(
                            ChildExecutionRecord.created_at,
                            ChildExecutionRecord.execution_id,
                        ).limit(limit)
                    )
                ).scalars()
            )
            total = int(
                (
                    await session.execute(select(func.count()).select_from(ChildExecutionRecord).where(predicate))
                ).scalar_one()
            )
            return tuple(_child_value(row) for row in rows), total

    async def latest_page_for_parent(
        self,
        parent_thread_id: str,
        *,
        after: tuple[bool, datetime, str] | None = None,
        limit: int = 20,
    ) -> tuple[tuple[ChildExecutionHead, ...], int]:
        """Page each child conversation's latest segment: running first, then newest first."""
        if not 1 <= limit <= 101:
            raise ValueError("child execution page is outside supported bounds")
        newer = aliased(ChildExecutionRecord)
        predicate = and_(
            ChildExecutionRecord.parent_thread_id == parent_thread_id,
            ~exists().where(newer.resumed_from == ChildExecutionRecord.execution_id),
        )
        running = case((ChildExecutionRecord.status == "running", 1), else_=0)
        statement = select(ChildExecutionRecord).where(predicate)
        if after is not None:
            after_running, after_created_at, after_execution_id = after
            if not after_execution_id or after_created_at.tzinfo is None or after_created_at.utcoffset() is None:
                raise ValueError("child execution cursor is invalid")
            rank = int(after_running)
            statement = statement.where(
                or_(
                    running < rank,
                    and_(
                        running == rank,
                        or_(
                            ChildExecutionRecord.created_at < after_created_at,
                            and_(
                                ChildExecutionRecord.created_at == after_created_at,
                                ChildExecutionRecord.execution_id < after_execution_id,
                            ),
                        ),
                    ),
                )
            )
        async with short_session(self._sessions) as session:
            rows = tuple(
                (
                    await session.execute(
                        statement.order_by(
                            running.desc(),
                            ChildExecutionRecord.created_at.desc(),
                            ChildExecutionRecord.execution_id.desc(),
                        ).limit(limit)
                    )
                ).scalars()
            )
            total = int(
                (
                    await session.execute(select(func.count()).select_from(ChildExecutionRecord).where(predicate))
                ).scalar_one()
            )
            return tuple(_child_value(row) for row in rows), total

    async def status_counts_for_roots(
        self,
        root_thread_ids: tuple[str, ...],
    ) -> tuple[dict[str, dict[ExecutionStatus, int]], dict[str, tuple[str, ...]]]:
        if not root_thread_ids:
            return {}, {}
        roots = (
            select(
                ThreadRecord.thread_id.label("thread_id"),
                ThreadRecord.thread_id.label("root_thread_id"),
            )
            .where(
                ThreadRecord.thread_id.in_(root_thread_ids),
                literal_column("+thread.parent_thread_id").is_(None),
            )
            .cte("thread_lineage", recursive=True)
        )
        descendants = select(
            ThreadRecord.thread_id,
            roots.c.root_thread_id,
        ).join(roots, ThreadRecord.parent_thread_id == roots.c.thread_id)
        lineage = roots.union_all(descendants)
        async with short_session(self._sessions) as session:
            rows = await session.execute(
                select(
                    lineage.c.root_thread_id,
                    ChildExecutionRecord.status,
                    func.count(),
                    func.json_group_array(ChildExecutionRecord.execution_id).filter(
                        ChildExecutionRecord.status == "running"
                    ),
                )
                .select_from(lineage)
                # Keep the bounded lineage as the outer loop, then omit roots with no executions.
                .outerjoin(
                    ChildExecutionRecord,
                    ChildExecutionRecord.parent_thread_id == lineage.c.thread_id,
                )
                .group_by(lineage.c.root_thread_id, ChildExecutionRecord.status)
                .having(ChildExecutionRecord.status.is_not(None))
            )
        counts: dict[str, dict[ExecutionStatus, int]] = {thread_id: {} for thread_id in root_thread_ids}
        running: dict[str, tuple[str, ...]] = {thread_id: () for thread_id in root_thread_ids}
        for root_thread_id, status, count, ids in rows:
            counts[root_thread_id][cast(ExecutionStatus, status)] = int(count)
            if status == "running":
                running[root_thread_id] = tuple(sorted(json.loads(ids)))
        return counts, running

    async def latest_for_child(self, child_thread_id: str) -> ChildExecutionHead | None:
        async with short_session(self._sessions) as session:
            record = await session.scalar(
                select(ChildExecutionRecord)
                .where(ChildExecutionRecord.child_thread_id == child_thread_id)
                .order_by(ChildExecutionRecord.segment_index.desc())
                .limit(1)
            )
            return None if record is None else _child_value(record)

    async def latest_checkpoint_for_child(self, child_thread_id: str) -> ChildExecutionHead | None:
        """The newest selected checkpoint or expired outcome; expiry stops fallback."""
        async with short_session(self._sessions) as session:
            record = await session.scalar(latest_child_checkpoint_query(child_thread_id))
            return None if record is None else _child_value(record)

    async def first_for_child(self, child_thread_id: str) -> ChildExecutionHead | None:
        return (await self.first_for_children((child_thread_id,))).get(child_thread_id)

    async def first_for_children(self, child_thread_ids: Iterable[str]) -> dict[str, ChildExecutionHead]:
        ids = tuple(dict.fromkeys(child_thread_ids))
        if not ids:
            return {}
        async with short_session(self._sessions) as session:
            rows = await session.scalars(
                select(ChildExecutionRecord).where(
                    ChildExecutionRecord.child_thread_id.in_(ids),
                    ChildExecutionRecord.segment_index == 0,
                )
            )
            return {row.child_thread_id: _child_value(row) for row in rows}

    async def select_checkpoint(
        self,
        *,
        execution_id: str,
        expected: ObjectRef | None,
        checkpoint: ObjectRef,
        child_run_id: str,
        updated_at: datetime | None = None,
        tool_completions: tuple[str, ...] = (),
    ) -> ChildExecutionHead:
        _require_kind(checkpoint, ObjectKind.child_checkpoint)
        now = _utc(updated_at)

        def persist(session: Session) -> ChildExecutionHead:
            record = session.get(ChildExecutionRecord, execution_id)
            if record is None:
                raise StoreIntegrityError("Child execution does not exist.", code="child_execution_missing")
            if record.status != "running":
                raise StoreConflictError("Child execution is already terminal.", code="child_execution_terminal")
            actual = _child_checkpoint_ref(record)
            if actual != expected:
                _conflict("child_checkpoint_conflict", _digest(expected), _digest(actual))
            from .tool_executions import consume_completions

            consume_completions(session, record.child_thread_id, tool_completions)
            record.child_run_id = child_run_id
            record.selected_checkpoint_schema_version = checkpoint.object_schema_version
            record.selected_checkpoint_digest = checkpoint.logical_digest
            record.updated_at = now
            session.flush()
            return _child_value(record)

        return await write_transaction(self._sessions, persist)

    async def finish(
        self,
        *,
        execution_id: str,
        status: ExecutionStatus,
        expected_checkpoint: ObjectRef | None,
        checkpoint: ObjectRef | None,
        child_run_id: str | None = None,
        failure: SafeFailure | None = None,
        completed_at: datetime | None = None,
        tool_completions: tuple[str, ...] = (),
    ) -> ChildExecutionHead:
        if status not in {"succeeded", "failed", "cancelled", "lost"}:
            raise ValueError("child terminal status is invalid")
        if status == "succeeded" and checkpoint is None:
            raise ValueError("successful child execution requires a checkpoint")
        if checkpoint is not None:
            _require_kind(checkpoint, ObjectKind.child_checkpoint)
        now = _utc(completed_at)
        failure_json = None if failure is None else json.dumps(failure.model_dump(mode="json"), separators=(",", ":"))

        def persist(session: Session) -> ChildExecutionHead:
            record = session.get(ChildExecutionRecord, execution_id)
            if record is None:
                raise StoreIntegrityError("Child execution does not exist.", code="child_execution_missing")
            if record.status != "running":
                raise StoreConflictError("Child execution is already terminal.", code="child_execution_terminal")
            actual = _child_checkpoint_ref(record)
            if actual != expected_checkpoint:
                _conflict("child_checkpoint_conflict", _digest(expected_checkpoint), _digest(actual))
            from .tool_executions import consume_completions

            consume_completions(session, record.child_thread_id, tool_completions)
            record.status = status
            if child_run_id is not None:
                record.child_run_id = child_run_id
            if checkpoint is not None:
                record.selected_checkpoint_schema_version = checkpoint.object_schema_version
                record.selected_checkpoint_digest = checkpoint.logical_digest
            record.failure_json = failure_json
            record.updated_at = now
            record.completed_at = now
            session.flush()
            return _child_value(record)

        return await write_transaction(self._sessions, persist)


class EnvironmentStateRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def get(self, key: EnvironmentBindingKey) -> EnvironmentBindingHead | None:
        async with short_session(self._sessions) as session:
            record = await session.get(EnvironmentBindingRecord, _binding_pk(key))
            return None if record is None else _binding_value(record)

    async def select(
        self,
        *,
        key: EnvironmentBindingKey,
        expected: ObjectRef | None,
        replacement: ObjectRef | None,
        updated_at: datetime | None = None,
    ) -> EnvironmentBindingHead:
        if replacement is not None:
            _require_kind(replacement, ObjectKind.environment_state)
        now = _utc(updated_at)

        def persist(session: Session) -> EnvironmentBindingHead:
            record = session.get(EnvironmentBindingRecord, _binding_pk(key))
            actual = None if record is None else _state_ref(record)
            if actual != expected:
                _conflict("environment_state_conflict", _digest(expected), _digest(actual))
            if record is None:
                record = EnvironmentBindingRecord(
                    **_binding_pk(key),
                    state_schema_version=None if replacement is None else replacement.object_schema_version,
                    state_digest=None if replacement is None else replacement.logical_digest,
                    updated_at=now,
                )
                session.add(record)
            else:
                record.state_schema_version = None if replacement is None else replacement.object_schema_version
                record.state_digest = None if replacement is None else replacement.logical_digest
                record.updated_at = now
            session.flush()
            return _binding_value(record)

        return await write_transaction(self._sessions, persist)


def child_display_source():
    return func.coalesce(
        ChildExecutionRecord.selected_checkpoint_digest,
        func.json_extract(ChildExecutionRecord.outcome_json, "$.display.logical_digest"),
    )


def latest_child_checkpoint_query(child_thread_id: str) -> Select[ChildExecutionRecord]:
    return (
        select(ChildExecutionRecord)
        .where(
            ChildExecutionRecord.child_thread_id == child_thread_id,
            child_display_source().is_not(None),
        )
        .order_by(ChildExecutionRecord.segment_index.desc())
        .limit(1)
    )


def _unarchived_worker_count():
    return (
        select(func.count())
        .select_from(CoordinatorWorkerRecord)
        .join(ThreadRecord, ThreadRecord.thread_id == CoordinatorWorkerRecord.worker_thread_id)
        .where(
            CoordinatorWorkerRecord.coordinator_thread_id == CoordinatorRecord.thread_id,
            ThreadRecord.archived.is_(False),
        )
        .correlate(CoordinatorRecord)
        .scalar_subquery()
    )


def _validate_directory_owner(
    value: ThreadConfiguration, *, parent_thread_id: str | None, coordinator_thread_id: str | None
) -> None:
    if value.working_directory_mode == "custom":
        return
    if parent_thread_id is not None or (
        value.working_directory_mode == "coordinator" and coordinator_thread_id is None
    ):
        raise StoreConflictError(
            "This Thread cannot follow the selected working directories.", code="thread_directory_source_invalid"
        )


def _configuration_record(thread_id: str, value: ThreadConfiguration) -> ThreadConfigurationRecord:
    return ThreadConfigurationRecord(
        thread_id=thread_id,
        version=value.version,
        project_id=value.project_id,
        agent_source_kind=value.agent_source.kind,
        agent_source_id=value.agent_source.id,
        default_model_id=value.default_model_id,
        private_network_access=value.private_network_access,
        model_controls_json=value.model_controls.model_dump_json(exclude_none=True),
        working_directory_mode=value.working_directory_mode,
        local_roots_json=_json_list(value.local_roots),
        environment_profile_id=value.environment_profile_id,
        environment_bindings_json=json.dumps([item.model_dump(mode="json") for item in value.environment_bindings]),
        default_environment=value.default_environment,
        browser_bindings_json=_json_list(value.browser_bindings),
        harness_plugin_ids_json=_json_list(value.harness_plugin_ids),
        environment_run_extension_ids_json=_json_list(value.environment_run_extension_ids),
        mcp_server_ids_json=_json_list(value.mcp_server_ids),
    )


def _assign_configuration(record: ThreadConfigurationRecord, value: ThreadConfiguration) -> None:
    record.version = value.version
    record.project_id = value.project_id
    record.agent_source_kind = value.agent_source.kind
    record.agent_source_id = value.agent_source.id
    record.default_model_id = value.default_model_id
    record.private_network_access = value.private_network_access
    record.model_controls_json = value.model_controls.model_dump_json(exclude_none=True)
    record.working_directory_mode = value.working_directory_mode
    record.local_roots_json = _json_list(value.local_roots)
    record.environment_profile_id = value.environment_profile_id
    record.environment_bindings_json = json.dumps([item.model_dump(mode="json") for item in value.environment_bindings])
    record.default_environment = value.default_environment
    record.browser_bindings_json = _json_list(value.browser_bindings)
    record.harness_plugin_ids_json = _json_list(value.harness_plugin_ids)
    record.environment_run_extension_ids_json = _json_list(value.environment_run_extension_ids)
    record.mcp_server_ids_json = _json_list(value.mcp_server_ids)


def _configuration_value(record: ThreadConfigurationRecord) -> ThreadConfiguration:
    from .contracts import (
        AcpAgentSource,
        AppAgentSource,
        BotAgentSource,
        ComputerAgentSource,
        DynamicAgentSource,
        LiveAgentSource,
        MemoryAgentSource,
    )

    source = (
        MemoryAgentSource()
        if record.agent_source_kind == "memory"
        else LiveAgentSource()
        if record.agent_source_kind == "live"
        else BotAgentSource()
        if record.agent_source_kind == "bot"
        else ComputerAgentSource()
        if record.agent_source_kind == "computer"
        else AppAgentSource(id=record.agent_source_id)
        if record.agent_source_kind == "app"
        else DynamicAgentSource(id=record.agent_source_id)
        if record.agent_source_kind == "dynamic"
        else AgentResourceSource(id=record.agent_source_id)
        if record.agent_source_kind == "agent"
        else AcpAgentSource(id=record.agent_source_id)
        if record.agent_source_kind == "acp_agent"
        else MarkdownSubagentSource(id=record.agent_source_id)
    )
    return ThreadConfiguration(
        version=record.version,
        project_id=record.project_id,
        agent_source=source,
        working_directory_mode=cast(
            WorkingDirectoryMode,
            "custom" if record.working_directory_mode == "legacy" else record.working_directory_mode,
        ),
        local_roots=_parse_list(record.local_roots_json),
        default_model_id=record.default_model_id,
        private_network_access=record.private_network_access,
        model_controls=ModelControlSelection.model_validate_json(record.model_controls_json),
        environment_profile_id=record.environment_profile_id,
        environment_bindings=tuple(
            EnvironmentBindingSelection.model_validate(item) for item in json.loads(record.environment_bindings_json)
        ),
        default_environment=record.default_environment,
        browser_bindings=tuple(json.loads(record.browser_bindings_json)),
        harness_plugin_ids=_parse_list(record.harness_plugin_ids_json),
        environment_run_extension_ids=_parse_list(record.environment_run_extension_ids_json),
        mcp_server_ids=_parse_list(record.mcp_server_ids_json),
    )


def _search_text(record: ThreadRecord) -> str:
    return "\n".join(
        (record.thread_id, record.title or "", record.first_input, record.latest_input, record.latest_reply)
    ).casefold()


def _set_archived(record: ThreadRecord, archived: bool, now: datetime) -> None:
    if record.archived != archived:
        record.archived = archived
        record.archived_at = now if archived else None
        record.archive_grace_until = None
        if not archived:
            record.restored_at = now


def _thread_value(record: ThreadRecord, configuration: ThreadConfiguration) -> Thread:
    completion = None
    if record.completion_run_id is not None:
        assert record.completion_digest is not None
        assert record.completed_at is not None
        completion = ThreadCompletion(
            version=record.completion_version,
            run_id=record.completion_run_id,
            continuation_id=record.completion_digest,
            completed_at=record.completed_at,
        )
    return Thread(
        memory_scope=record.memory_scope,
        app_id=record.app_id,
        app_key=record.app_key,
        schedule_id=record.schedule_id,
        schedule_occurrence_id=record.schedule_occurrence_id,
        hidden=record.hidden,
        read_model=_read_model(record),
        git_branch_snapshot=(
            GitBranchSnapshot.model_validate_json(record.git_branch_snapshot) if record.git_branch_snapshot else None
        ),
        completion=completion,
        last_execution=(
            ThreadExecution.model_validate_json(record.last_execution_json)
            if record.last_execution_json is not None
            else None
        ),
        thread_id=record.thread_id,
        parent_thread_id=record.parent_thread_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
        metadata_version=record.metadata_version,
        title=record.title,
        excerpt=ConversationExcerpt.model_validate(
            {
                "first_input": record.first_input,
                "latest_input": record.latest_input,
                "latest_reply": record.latest_reply,
                "reply_kind": record.reply_kind,
            }
        ),
        activity_at=record.activity_at,
        touched_at=record.touched_at,
        archived=record.archived,
        archived_at=record.archived_at,
        starred=record.starred,
        pinned_at=record.pinned_at,
        unread=record.unread,
        read_state_version=record.read_state_version,
        history_revision=record.history_revision,
        configuration=configuration,
        initial_state=ObjectRef(
            object_kind=ObjectKind.thread_initial_state,
            object_schema_version=record.initial_state_schema_version,
            logical_digest=record.initial_state_digest,
        ),
        continuation=_continuation_ref(record),
    )


def _read_model(record: ThreadRecord) -> ThreadReadModel | None:
    if (
        record.read_model_json is None
        or record.read_model_digest != record.continuation_digest
        or record.read_model_schema_version != record.continuation_schema_version
    ):
        return None
    return ThreadReadModel.model_validate_json(record.read_model_json)


def _continuation_ref(record: ThreadRecord) -> ObjectRef | None:
    if record.continuation_digest is None or record.continuation_schema_version is None:
        return None
    return ObjectRef(
        object_kind=ObjectKind.continuation,
        object_schema_version=record.continuation_schema_version,
        logical_digest=record.continuation_digest,
    )


def _configuration_reference(record: AcceptedConfigurationRecord) -> ObjectRef:
    return ObjectRef(
        object_kind=ObjectKind.configuration_generation,
        object_schema_version=record.object_schema_version,
        logical_digest=record.object_digest,
    )


def _child_checkpoint_ref(record: ChildExecutionRecord) -> ObjectRef | None:
    if record.selected_checkpoint_digest is None or record.selected_checkpoint_schema_version is None:
        return None
    return ObjectRef(
        object_kind=ObjectKind.child_checkpoint,
        object_schema_version=record.selected_checkpoint_schema_version,
        logical_digest=record.selected_checkpoint_digest,
    )


def _child_value(record: ChildExecutionRecord) -> ChildExecutionHead:
    return ChildExecutionHead(
        execution_id=record.execution_id,
        parent_thread_id=record.parent_thread_id,
        child_thread_id=record.child_thread_id,
        child_run_id=record.child_run_id,
        segment_index=record.segment_index,
        run_composition=ObjectRef(
            object_kind=ObjectKind.run_composition,
            object_schema_version=record.run_composition_schema_version,
            logical_digest=record.run_composition_digest,
        ),
        status=cast(ExecutionStatus, record.status),
        selected_checkpoint=_child_checkpoint_ref(record),
        outcome=ChildOutcome.model_validate_json(record.outcome_json) if record.outcome_json is not None else None,
        resumed_from=record.resumed_from,
        failure=(None if record.failure_json is None else SafeFailure.model_validate(json.loads(record.failure_json))),
        created_at=record.created_at,
        updated_at=record.updated_at,
        completed_at=record.completed_at,
    )


def _binding_pk(key: EnvironmentBindingKey) -> dict[str, str]:
    return {
        "thread_id": key.thread_id,
        "environment_profile_id": key.environment_profile_id,
        "profile_digest": key.profile_digest,
        "adapter_key": key.adapter_key,
        "normalized_root": key.normalized_root,
        "device_id": key.device_id,
        "alias": key.alias,
    }


def _binding_value(record: EnvironmentBindingRecord) -> EnvironmentBindingHead:
    key = EnvironmentBindingKey(
        thread_id=record.thread_id,
        environment_profile_id=record.environment_profile_id,
        profile_digest=record.profile_digest,
        adapter_key=record.adapter_key,
        normalized_root=record.normalized_root,
        device_id=record.device_id,
        alias=record.alias,
    )
    return EnvironmentBindingHead(key=key, state=_state_ref(record), updated_at=record.updated_at)


def _state_ref(record: EnvironmentBindingRecord) -> ObjectRef | None:
    if record.state_digest is None or record.state_schema_version is None:
        return None
    return ObjectRef(
        object_kind=ObjectKind.environment_state,
        object_schema_version=record.state_schema_version,
        logical_digest=record.state_digest,
    )


def _require_kind(reference: ObjectRef, kind: ObjectKind) -> None:
    if reference.object_kind is not kind:
        raise ValueError(f"object reference must have kind {kind.value}")


def _json_list(values: tuple[str, ...]) -> str:
    return json.dumps(values, separators=(",", ":"))


def _parse_list(value: str) -> tuple[str, ...]:
    parsed = json.loads(value)
    if not isinstance(parsed, list) or any(not isinstance(item, str) for item in parsed):
        raise StoreIntegrityError("Stored resource list is invalid.", code="stored_configuration_invalid")
    return tuple(parsed)


def _utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("persistence timestamps must include a UTC offset")
    return value.astimezone(UTC)


def _digest(value: ObjectRef | None) -> str | None:
    return None if value is None else value.logical_digest


def _conflict(code: str, expected: object, actual: object) -> None:
    raise StoreConflictError(
        "A mutable Harness UI head changed concurrently.",
        code=code,
        details={"expected": expected, "actual": actual},
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


__all__ = [
    "ChildExecutionRepository",
    "ConfigurationRepository",
    "EnvironmentStateRepository",
    "ThreadRepository",
]
