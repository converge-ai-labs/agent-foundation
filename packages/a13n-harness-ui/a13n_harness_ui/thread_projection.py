"""Detached Thread, Project, continuation, and transcript projections."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from time import monotonic
from typing import Literal, TypedDict, Unpack
from weakref import WeakValueDictionary

from a13n_harness import DeferredToolRequests
from a13n_harness.acp import acp_host_tool_turn_id
from a13n_harness.capabilities.working_state import WORKING_STATE_CAPABILITY_ID, Task, TaskState, WorkingState
from a13n_harness.content import ContentItem, prompt_content, request_input_content
from a13n_harness.model_context import user_prompt_content
from a13n_harness.state import encode_messages
from a13n_harness.tools._output import tool_execution_value
from a13n_logging import get_logger
from a13n_stream_protocol import tool_result_content
from a13n_stream_protocol.citations import project_citations
from a13n_stream_protocol.messages import ContentMetadata, project_input_content
from anyio import Lock, to_thread
from pydantic import BaseModel, Field, JsonValue, TypeAdapter, ValidationError
from pydantic_ai.messages import (
    InstructionBaselinePart,
    InstructionDeltaPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    NativeToolCallPart,
    NativeToolReturnPart,
    RetryFeedbackPart,
    RetryPromptPart,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from a13n_harness_ui.acp_saved_selection import saved_acp_selection_matches
from a13n_harness_ui.acp_sessions import AcpOption, AcpSessions, AcpSessionState, acp_options_scope
from a13n_harness_ui.background_input import ACTIVITY_SOURCES
from a13n_harness_ui.composition import CompositionAcceptanceService
from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedRunComposition
from a13n_harness_ui.configuration.models import LoadedHarnessUiConfiguration
from a13n_harness_ui.conversation import (
    TRANSCRIPT_PREFIX_LIMIT,
    TRANSCRIPT_TEXT_LIMIT,
    TRANSCRIPT_TRUNCATION,
    excerpt_text,
    input_excerpt,
)
from a13n_harness_ui.display_history import DisplayHistory
from a13n_harness_ui.environment_profiles import FULL_CONTROL_PROFILE_ID
from a13n_harness_ui.errors import StoreConflictError, ThreadError
from a13n_harness_ui.mcp_apps.models import AppReference
from a13n_harness_ui.mcp_apps.snapshots import app_references
from a13n_harness_ui.storage import (
    Continuation,
    LocalStore,
    ObjectRef,
    StoredChildCheckpoint,
    StoredThreadInitialState,
    Thread,
)
from a13n_harness_ui.storage.contracts import (
    ChildExecutionHead,
    Coordinator,
    ResolvedThreadConfiguration,
    ThreadConfiguration,
)
from a13n_harness_ui.storage.display import read_display_windows
from a13n_harness_ui.storage.inspection import InspectionData, InspectionHeader, InspectionTurn
from a13n_harness_ui.surfaces import (
    AgentSourceView,
    ContextUsageView,
    DeferredRequestView,
    NotePage,
    NoteView,
    PeerSessionCost,
    PeerUsageCoverage,
    ProjectSummary,
    RootActivityState,
    RootActivityView,
    SurfaceModel,
    TaskPage,
    TaskView,
    ThreadConfigurationView,
    ThreadDetail,
    ThreadModelDisplay,
    ThreadPage,
    ThreadSummary,
    TranscriptEntry,
    TranscriptInputPage,
    TranscriptPage,
    TranscriptPart,
    TranscriptTurn,
)
from a13n_harness_ui.thread_files import ThreadFiles
from a13n_harness_ui.tool_evidence import applied_edit
from a13n_harness_ui.tool_images import tool_image_unavailable, tool_images
from a13n_harness_ui.working_directories import resolve_working_directories

_MAX_CURSOR_BYTES = 3072
_MAX_JSON_BYTES = 64 * 1024
_JSON_ADAPTER = TypeAdapter(JsonValue)
_ROOT_INACTIVE = RootActivityView(state=RootActivityState.inactive)
type RootActivityLookup = Callable[[str], Awaitable[RootActivityView]]
type RootActivityBatchLookup = Callable[[tuple[str, ...]], Awaitable[Mapping[str, RootActivityView]]]
type ActiveThreadIdsLookup = Callable[[], Awaitable[tuple[str, ...]]]


class _ThreadFilters(TypedDict, total=False):
    memory: bool
    query: str | None
    project_id: str | None
    include_archived: bool
    archived_only: bool
    starred: bool | None
    pinned: bool | None
    unread: bool | None
    project_ids: tuple[str, ...] | None
    projectless: bool
    coordinator_thread_id: str | None
    independent_only: bool
    visible_thread_ids: tuple[str, ...] | None
    include_hidden: bool
    exclude_app_threads: bool
    app_id: str | None
    sort: Literal["updated", "activity", "touched", "pinned"]
    active_only: bool | None
    active_thread_ids: tuple[str, ...]
    cursor: str | None
    limit: int


@dataclass(frozen=True, slots=True)
class _ThreadRecordPage:
    threads: tuple[Thread, ...]
    total: int
    next_cursor: str | None


class _ThreadCursor(SurfaceModel):
    memory: bool = False
    version: Literal["1"] = "1"
    kind: Literal["threads"] = "threads"
    query: str | None
    project_id: str | None = None
    project_ids: tuple[str, ...] | None = None
    project_ids_digest: str | None = None
    projectless: bool = False
    coordinator_thread_id: str | None = None
    independent_only: bool = False
    visible_thread_ids: tuple[str, ...] | None = None
    include_hidden: bool = False
    exclude_bot: bool = False
    exclude_app_threads: bool = False
    app_id: str | None = None
    sort: Literal["updated", "activity", "touched", "pinned"] = "updated"
    include_archived: bool
    archived_only: bool = False
    starred: bool | None = None
    pinned: bool | None = None
    unread: bool | None = None
    active_only: bool | None = None
    pending_only: bool | None = None
    updated_at: datetime
    thread_id: str


class _TranscriptCursor(SurfaceModel):
    version: Literal["1"] = "1"
    kind: Literal["transcript"] = "transcript"
    thread_id: str
    continuation_id: str
    position: int
    direction: Literal["earlier", "later"] = "earlier"


class _InputCursor(SurfaceModel):
    thread_id: str
    continuation_id: str
    position: int = Field(ge=0)


class ThreadInspection(SurfaceModel):
    context_empty: bool = False
    run_composition: ObjectRef | None = None
    latest_request_tokens: int | None = None
    notes: NotePage = Field(default_factory=NotePage)
    tasks: TaskPage = Field(default_factory=TaskPage)


class ThreadProjectionService:
    """Read durable authority and return detached values for all App surfaces."""

    def __init__(
        self,
        *,
        store: LocalStore,
        configurations: CompositionAcceptanceService,
        acp_sessions: AcpSessions,
        thread_files: ThreadFiles | None = None,
        root_activity: RootActivityLookup | None = None,
        root_activities: RootActivityBatchLookup | None = None,
        active_thread_ids: ActiveThreadIdsLookup | None = None,
    ) -> None:
        self._store = store
        self._configurations = configurations
        self._acp_sessions = acp_sessions
        self._thread_files = thread_files
        self._root_activity = root_activity
        self._root_activities = root_activities
        self._active_thread_ids = active_thread_ids
        self._inspection_loads: WeakValueDictionary[str, Lock] = WeakValueDictionary()

    def set_root_activity_lookup(
        self,
        lookup: RootActivityLookup,
        batch_lookup: RootActivityBatchLookup | None = None,
        active_thread_ids: ActiveThreadIdsLookup | None = None,
    ) -> None:
        self._root_activity = lookup
        self._root_activities = batch_lookup
        self._active_thread_ids = active_thread_ids

    async def get_thread(self, thread_id: str) -> ThreadSummary:
        thread, owner, coordinator, worker_count = await self._required_thread_with_roles(thread_id)
        return await self._summary(
            thread,
            configuration=await self._single_configuration(thread, owner),
            owner=owner,
            coordinator=coordinator,
            worker_count=worker_count,
        )

    async def list_threads(self, **filters: Unpack[_ThreadFilters]) -> ThreadPage:
        page = await self.list_thread_records(**filters)
        return ThreadPage(
            threads=await self.summarize_records(page.threads), total=page.total, next_cursor=page.next_cursor
        )

    async def list_thread_records(
        self,
        *,
        memory: bool = False,
        query: str | None = None,
        project_id: str | None = None,
        include_archived: bool = False,
        archived_only: bool = False,
        starred: bool | None = None,
        pinned: bool | None = None,
        unread: bool | None = None,
        project_ids: tuple[str, ...] | None = None,
        projectless: bool = False,
        coordinator_thread_id: str | None = None,
        independent_only: bool = False,
        visible_thread_ids: tuple[str, ...] | None = None,
        include_hidden: bool = False,
        exclude_bot: bool = False,
        exclude_app_threads: bool = False,
        app_id: str | None = None,
        sort: Literal["updated", "activity", "touched", "pinned"] = "updated",
        active_only: bool | None = None,
        active_thread_ids: tuple[str, ...] = (),
        pending_only: bool | None = None,
        waiting_ids: tuple[str, ...] = (),
        cursor: str | None = None,
        limit: int = 20,
        count: Literal["filtered", "unpartitioned", "none"] = "filtered",
    ) -> _ThreadRecordPage:
        normalized_query = _normalize_query(query)
        if coordinator_thread_id is not None and independent_only:
            raise ThreadError("Choose workers or independent Threads, not both.", code="thread_page_invalid")
        if sum((project_id is not None, project_ids is not None, projectless)) > 1:
            raise ThreadError("Choose only one Project filter.", code="thread_page_invalid")
        if project_ids is not None:
            project_ids = tuple(sorted(set(project_ids)))
        project_ids_digest = (
            hashlib.sha256(json.dumps(project_ids).encode()).hexdigest() if project_ids is not None else None
        )
        if not 1 <= limit <= 100:
            raise ThreadError("Thread page is outside supported bounds.", code="thread_page_invalid")
        before: tuple[datetime, str] | None = None
        if cursor is not None:
            decoded = _decode_cursor(cursor, _ThreadCursor, code="thread_cursor_invalid")
            if (
                decoded.memory != memory
                or decoded.query != normalized_query
                or decoded.project_id != project_id
                or decoded.include_archived is not include_archived
                or decoded.archived_only is not archived_only
                or decoded.starred is not starred
                or decoded.pinned is not pinned
                or decoded.unread is not unread
                or (
                    decoded.project_ids_digest != project_ids_digest
                    if decoded.project_ids_digest is not None
                    else decoded.project_ids != project_ids
                )
                or decoded.projectless != projectless
                or decoded.coordinator_thread_id != coordinator_thread_id
                or decoded.independent_only != independent_only
                or decoded.visible_thread_ids != visible_thread_ids
                or decoded.include_hidden is not include_hidden
                or decoded.exclude_bot is not exclude_bot
                or decoded.exclude_app_threads is not exclude_app_threads
                or decoded.app_id != app_id
                or decoded.sort != sort
                or decoded.active_only != active_only
                or decoded.pending_only != pending_only
            ):
                raise ThreadError("Thread cursor belongs to another query.", code="thread_cursor_mismatch")
            before = (decoded.updated_at, decoded.thread_id)
        stored, total = await self._store.threads.list(
            memory=memory,
            query=normalized_query,
            project_id=project_id,
            include_archived=include_archived,
            archived_only=archived_only,
            starred=starred,
            pinned=pinned,
            unread=unread,
            project_ids=project_ids,
            projectless=projectless,
            coordinator_thread_id=coordinator_thread_id,
            independent_only=independent_only,
            sort=sort,
            thread_ids=(
                tuple(item for item in active_thread_ids if visible_thread_ids is None or item in visible_thread_ids)
                if active_only is True
                else visible_thread_ids
            ),
            exclude_thread_ids=active_thread_ids if active_only is False else (),
            pending_only=pending_only,
            waiting_ids=waiting_ids,
            include_hidden=include_hidden,
            exclude_bot=exclude_bot,
            exclude_app_threads=exclude_app_threads,
            app_id=app_id,
            before=before,
            limit=limit + 1,
            count=count,
        )
        visible = stored[:limit]
        next_cursor = None
        if len(stored) > limit:
            last = visible[-1]
            next_cursor = _encode_cursor(
                _ThreadCursor(
                    memory=memory,
                    query=normalized_query,
                    project_id=project_id,
                    include_archived=include_archived,
                    archived_only=archived_only,
                    starred=starred,
                    pinned=pinned,
                    unread=unread,
                    active_only=active_only,
                    pending_only=pending_only,
                    updated_at={
                        "updated": last.updated_at,
                        "activity": last.activity_at or last.created_at,
                        "touched": last.touched_at or last.created_at,
                        "pinned": last.pinned_at or last.created_at,
                    }[sort],
                    # A filter can cover many unavailable Projects; keep its cursor bounded.
                    project_ids_digest=project_ids_digest,
                    projectless=projectless,
                    coordinator_thread_id=coordinator_thread_id,
                    independent_only=independent_only,
                    visible_thread_ids=visible_thread_ids,
                    include_hidden=include_hidden,
                    exclude_bot=exclude_bot,
                    exclude_app_threads=exclude_app_threads,
                    app_id=app_id,
                    sort=sort,
                    thread_id=last.thread_id,
                )
            )
        return _ThreadRecordPage(threads=visible, total=total, next_cursor=next_cursor)

    async def lookup_thread_records(
        self, thread_ids: tuple[str, ...], *, memory: bool = False, include_hidden: bool = True
    ) -> tuple[Thread, ...]:
        """Bounded root lookup, including archived and off-page conversations; no history hydration."""
        if not 1 <= len(thread_ids) <= 100 or any(not item or len(item) > 80 for item in thread_ids):
            raise ThreadError("Thread lookup is outside supported bounds.", code="thread_page_invalid")
        stored, _ = await self._store.threads.list(
            memory=memory,
            thread_ids=tuple(set(thread_ids)),
            include_archived=True,
            include_hidden=include_hidden,
            limit=100,
            count="none",
        )
        return stored

    async def lookup_threads(self, thread_ids: tuple[str, ...], *, memory: bool = False) -> ThreadPage:
        stored = await self.lookup_thread_records(thread_ids, memory=memory)
        return ThreadPage(threads=await self.summarize_records(stored), total=len(stored))

    async def summarize_records(self, records: Sequence[Thread]) -> tuple[ThreadSummary, ...]:
        if not records:
            return ()
        thread_ids = tuple(item.thread_id for item in records)
        activities = {} if self._root_activities is None else await self._root_activities(thread_ids)
        owners, coordinators, worker_counts = await self._store.threads.roles(thread_ids)
        source = (
            await self._configurations.current()
            if any(item.configuration.working_directory_mode != "custom" for item in records)
            else None
        )
        owner_configurations = await self._store.threads.configurations_for(
            {
                owners[item.thread_id]
                for item in records
                if item.configuration.working_directory_mode == "coordinator" and item.thread_id in owners
            }
        )
        return tuple(
            [
                await self._summary(
                    item,
                    configuration=_effective_view(
                        item.configuration, source, owner_configurations.get(owners.get(item.thread_id, ""))
                    ),
                    activity=activities.get(item.thread_id),
                    owner=owners.get(item.thread_id),
                    coordinator=coordinators.get(item.thread_id),
                    worker_count=worker_counts.get(item.thread_id, 0),
                )
                for item in records
            ]
        )

    async def detail(
        self,
        thread_id: str,
        *,
        acp_live_peer: tuple[PeerSessionCost | None, PeerUsageCoverage | None, str | None] = (None, None, None),
    ) -> ThreadDetail:
        from a13n_harness_ui.bot_models import BOT_THREAD_ID

        thread, owner, coordinator, worker_count = await self._required_thread_with_roles(thread_id)
        summary = await self._summary(
            thread,
            configuration=await self._single_configuration(thread, owner),
            owner=owner,
            coordinator=coordinator,
            worker_count=worker_count,
        )
        continuation_id = None
        requests: tuple[DeferredRequestView, ...] = ()
        if thread.parent_thread_id is not None:
            child = await self._store.child_executions.latest_checkpoint_for_child(thread_id)
            if child is not None and child.selected_checkpoint is not None:
                continuation_id = child.selected_checkpoint.logical_digest
        elif thread.continuation is not None:
            continuation_id = thread.continuation.logical_digest
            if thread.read_model is not None:
                requests = _deferred_requests(thread.read_model.deferred_requests)
        actions: list[Literal["run", "respond", "wait", "steer", "cancel", "archive", "clear_context"]] = []
        if summary.root_activity.state is RootActivityState.inactive:
            if not thread.archived:
                if thread.continuation is None or thread.read_model is not None:
                    actions.append("run")
                    if requests:
                        actions.append("respond")
                has_active_workers = (
                    coordinator is not None
                    and worker_count > 0
                    and self._active_thread_ids is not None
                    and thread_id in await self._store.threads.unarchived_worker_owners(await self._active_thread_ids())
                )
                if not has_active_workers:
                    actions.append("archive")
                if thread.parent_thread_id is None and thread.continuation is not None:
                    actions.append("clear_context")
        else:
            actions.extend(summary.root_activity.available_actions)
        if thread_id == BOT_THREAD_ID:
            actions = [action for action in actions if action in {"respond", "wait", "cancel"}]
        is_acp = thread.configuration.agent_source.kind == "acp_agent"
        saved = await self._acp_session_state(thread_id) if is_acp else None
        return ThreadDetail(
            thread=summary,
            peer_reported_session_cost=(acp_live_peer[0] or (saved.peer_reported_session_cost if saved else None))
            if is_acp
            else None,
            peer_tier=acp_live_peer[2] if is_acp else None,
            continuation_id=continuation_id,
            deferred_requests=requests,
            available_actions=() if thread.memory_scope is not None else tuple(actions),
            model_display=await self._acp_model_display(thread, summary.configuration)
            if thread.configuration.agent_source.kind == "acp_agent"
            else None,
        )

    def active_acp_model_display(self, thread_id: str, *, agent_name: str, preset: str | None) -> ThreadModelDisplay:
        """Project the resident for a caller that has checked the active receipt."""
        model, model_id, thinking = _acp_option_display(self._acp_sessions.options(thread_id))
        return ThreadModelDisplay(
            agent_name=agent_name,
            model_name=model,
            model_id=model_id,
            model_identity=preset if preset != "custom" else None,
            thinking_summary=thinking,
            external=True,
        )

    async def _acp_model_display(
        self, thread: Thread, configuration: ThreadConfigurationView
    ) -> ThreadModelDisplay | None:
        if not configuration.working_directories_available:
            return None
        agent_id = configuration.agent_source.id
        source = await self._configurations.current()
        resource = source.acp_agents.get(agent_id) if source is not None else None
        display = ThreadModelDisplay(
            agent_name=resource.name if resource is not None else agent_id,
            model_identity=resource.preset if resource is not None and resource.preset != "custom" else None,
            external=True,
        )
        if (
            resource is None
            or configuration.environment_profile_id != FULL_CONTROL_PROFILE_ID
            or configuration.environment_bindings
        ):
            return display
        cwd = configuration.local_roots[0] if configuration.local_roots else str(self._store.settings.data_root)
        scope = acp_options_scope(resource, cwd)
        options = self._acp_sessions.live_options(thread.thread_id, scope=scope)
        model_name = model_id = thinking_summary = None
        if options is not None:
            model_name, model_id, thinking_summary = _acp_option_display(options)
        elif (raw := await self._store.threads.acp_state(thread.thread_id)) is not None:
            saved = AcpSessionState.model_validate_json(raw)
            if await saved_acp_selection_matches(self._store, self._thread_files, thread, saved, scope):
                model_name, model_id, thinking_summary = _saved_acp_option_display(saved)
        return display.model_copy(
            update={"model_name": model_name, "model_id": model_id, "thinking_summary": thinking_summary}
        )

    async def retains_mcp_app(self, reference: AppReference) -> bool:
        """Search the selected display history, including entries outside the visible page."""
        thread = await self._required_thread(reference.thread_id)
        _, header = await self._inspection_header(thread)
        for start in range(0, header.message_count, 100):
            entries = await self._inspection_entries(
                thread.thread_id, header.source_id, tuple(range(start, min(start + 100, header.message_count)))
            )
            if any(reference in part.mcp_apps for entry in entries for part in entry.parts):
                return True
        return False

    async def transcript(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        turn_id: str | None = None,
    ) -> TranscriptPage:
        if not 1 <= limit <= 100:
            raise ThreadError("Transcript page is outside supported bounds.", code="thread_history_page_invalid")
        thread = await self._required_thread(thread_id)
        decoded = _decode_cursor(cursor, _TranscriptCursor, code="thread_history_cursor_invalid") if cursor else None
        if decoded and decoded.thread_id != thread_id:
            raise ThreadError("Cursor belongs to another Thread.", code="thread_history_cursor_mismatch")
        thread, header = await self._inspection_header(
            thread, expected_continuation_id, decoded.continuation_id if decoded else None
        )
        continuation_id = header.source_id
        upper_bound = header.message_count
        if turn_id is not None and cursor is None:
            selected = await self._store.inspections.turns(thread_id, continuation_id, turn_id=turn_id, limit=1)
            selected_turn = TranscriptTurn.model_validate_json(selected[0]) if selected else None
            if selected_turn is None:
                raise ThreadError("Input is not in the selected history.", code="thread_history_input_missing")
            upper_bound = selected_turn.end_position
        position = max(0, upper_bound - limit)
        if decoded is not None:
            if decoded.direction == "later":
                position = decoded.position
                upper_bound = min(header.message_count, position + limit)
            else:
                upper_bound = decoded.position
                position = max(0, upper_bound - limit)
        if upper_bound > header.message_count or position > header.message_count or min(position, upper_bound) < 0:
            raise ThreadError(
                "Transcript cursor is outside the selected history.", code="thread_history_cursor_invalid"
            )
        entries = await self._inspection_entries(thread_id, continuation_id, tuple(range(position, upper_bound)))
        next_cursor = None
        if position > 0:
            next_cursor = _encode_cursor(
                _TranscriptCursor(
                    thread_id=thread_id,
                    continuation_id=continuation_id,
                    position=position,
                )
            )
        visible_turns = tuple(
            TranscriptTurn.model_validate_json(value)
            for value in await self._store.inspections.turns(
                thread_id, continuation_id, lower=position, upper=upper_bound
            )
        )
        boundaries = sorted(
            {
                boundary
                for turn in visible_turns
                for boundary in (turn.input_position, turn.output_position, *turn.app_positions)
                if boundary is not None and not position <= boundary < upper_bound
            }
        )
        # Conversation navigation skips the process pages of turns already visible.
        # Entry cursors remain available for each independent execution reader.
        earlier_turn_position = min((turn.input_position for turn in visible_turns), default=position)
        later_turn_position = max((turn.end_position for turn in visible_turns), default=upper_bound)
        return TranscriptPage(
            earlier_turns_cursor=_encode_cursor(
                _TranscriptCursor(thread_id=thread_id, continuation_id=continuation_id, position=earlier_turn_position)
            )
            if earlier_turn_position > 0
            else None,
            later_turns_cursor=_encode_cursor(
                _TranscriptCursor(
                    thread_id=thread_id,
                    continuation_id=continuation_id,
                    position=later_turn_position,
                    direction="later",
                )
            )
            if later_turn_position < header.message_count
            else None,
            turns=visible_turns,
            boundary_entries=await self._inspection_entries(thread_id, continuation_id, tuple(boundaries)),
            newer_cursor=_encode_cursor(
                _TranscriptCursor(
                    thread_id=thread_id, continuation_id=continuation_id, position=upper_bound, direction="later"
                )
            )
            if upper_bound < header.message_count
            else None,
            completion_version=0 if thread.completion is None else thread.completion.version,
            continuation_id=continuation_id,
            entries=entries,
            total=header.message_count,
            next_cursor=next_cursor,
        )

    async def tool_execution_input(self, thread_id: str, tool_call_id: str) -> tuple[str | None, bool]:
        """Read the latest retained call with the execution tool-call identity."""
        thread = await self._required_thread(thread_id)
        _, header = await self._inspection_header(thread)
        candidates = await self._store.inspections.matching_entries(thread_id, header.source_id, tool_call_id)
        entries = await to_thread.run_sync(
            lambda: tuple(TranscriptEntry.model_validate_json(value) for value in candidates)
        )
        for entry in entries:
            for part in entry.parts:
                if part.kind == "tool_call" and part.tool_call_id == tool_call_id:
                    value = part.value
                    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), bool(
                        part.value_omitted
                    )
        return None, False

    async def tool_call_turn(self, thread_id: str, tool_call_id: str) -> tuple[str, str | None]:
        """Locate a tool call in the selected history; absent after rewind or another branch."""
        thread = await self._required_thread(thread_id)
        _, header = await self._inspection_header(thread)
        candidates = await self._store.inspections.matching_entries(thread_id, header.source_id, tool_call_id)
        entries = await to_thread.run_sync(
            lambda: tuple(TranscriptEntry.model_validate_json(value) for value in candidates)
        )
        position = next(
            (
                entry.position
                for entry in entries
                for part in entry.parts
                if part.kind == "tool_call" and part.tool_call_id == tool_call_id
            ),
            None,
        )
        # Older unanchored ACP calls used the Run ID as the call ID itself.
        fallback_turn_id = acp_host_tool_turn_id(tool_call_id) or tool_call_id
        turns = await self._store.inspections.turns(
            thread_id,
            header.source_id,
            lower=position,
            upper=None if position is None else position + 1,
            turn_id=fallback_turn_id if position is None else None,
            limit=1,
        )
        return header.source_id, TranscriptTurn.model_validate_json(turns[0]).turn_id if turns else None

    async def title_entries(self, thread_id: str) -> tuple[TranscriptEntry, ...]:
        thread = await self._required_thread(thread_id)
        _, header = await self._inspection_header(thread)
        entries = await self._store.inspections.title_entries(thread_id, header.source_id)
        return tuple(TranscriptEntry.model_validate_json(entry) for entry in entries)

    async def transcript_inputs(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 100,
    ) -> TranscriptInputPage:
        if not 1 <= limit <= 100:
            raise ThreadError("Input page is outside supported bounds.", code="thread_history_page_invalid")
        thread = await self._required_thread(thread_id)
        decoded = _decode_cursor(cursor, _InputCursor, code="thread_history_cursor_invalid") if cursor else None
        if decoded and decoded.thread_id != thread_id:
            raise ThreadError("Cursor belongs to another Thread.", code="thread_history_cursor_mismatch")
        _, header = await self._inspection_header(
            thread, expected_continuation_id, decoded.continuation_id if decoded else None
        )
        continuation_id = header.source_id
        position = 0
        if decoded is not None:
            position = decoded.position
        if position > header.turn_count:
            raise ThreadError("Input cursor is outside history.", code="thread_history_cursor_invalid")
        end = min(header.turn_count, position + limit)
        turns = tuple(
            TranscriptTurn.model_validate_json(value)
            for value in await self._store.inspections.turns(thread_id, continuation_id, position=position, limit=limit)
        )
        if len(turns) != end - position:
            raise ThreadError("History changed before input projection.", code="thread_history_continuation_changed")
        return TranscriptInputPage(
            continuation_id=continuation_id,
            turns=turns,
            next_cursor=_encode_cursor(_InputCursor(thread_id=thread_id, continuation_id=continuation_id, position=end))
            if end < header.turn_count
            else None,
        )

    async def transcript_entry(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str,
        position: int,
    ) -> TranscriptEntry:
        thread = await self._required_thread(thread_id)
        _, header = await self._inspection_header(thread, expected_continuation_id)
        continuation_id = header.source_id
        if position < 0 or position >= header.message_count:
            raise ThreadError("Transcript position is invalid.", code="thread_history_position_invalid")
        return (await self._inspection_entries(thread_id, continuation_id, (position,)))[0]

    async def projects(self) -> tuple[ProjectSummary, ...]:
        source = await self._configurations.current()
        if source is None:
            raise ThreadError(
                "No accepted Harness UI configuration is selected.",
                code="configuration_not_accepted",
            )
        recency = await self._store.threads.project_recency()
        return tuple(
            ProjectSummary(
                project_id=project.id,
                name=project.name,
                position=project.position,
                roots=tuple(root.path for root in project.roots),
                last_active_at=recency.get(project.id),
                defaults=project.defaults,
            )
            for project in sorted(source.projects.values(), key=lambda item: (item.position, item.id))
        )

    async def _required_thread(self, thread_id: str) -> Thread:
        thread = await self._store.threads.get(thread_id)
        if thread is None:
            raise ThreadError("Thread does not exist.", code="thread_missing")
        return thread

    async def _required_thread_with_roles(self, thread_id: str) -> tuple[Thread, str | None, Coordinator | None, int]:
        result = await self._store.threads.get_with_roles(thread_id)
        if result is None:
            raise ThreadError("Thread does not exist.", code="thread_missing")
        return result

    async def _single_configuration(self, thread: Thread, owner: str | None) -> ThreadConfigurationView:
        configuration = thread.configuration
        if configuration.working_directory_mode == "custom":
            return _configuration(configuration)
        owners = (
            await self._store.threads.configurations_for({owner})
            if owner is not None and configuration.working_directory_mode == "coordinator"
            else {}
        )
        return _effective_view(configuration, await self._configurations.current(), owners.get(owner or ""))

    async def _summary(
        self,
        thread: Thread,
        *,
        configuration: ThreadConfigurationView,
        activity: RootActivityView | None = None,
        owner: str | None,
        coordinator: Coordinator | None,
        worker_count: int,
    ) -> ThreadSummary:
        if activity is None:
            activity = _ROOT_INACTIVE
            if thread.parent_thread_id is None and self._root_activity is not None:
                activity = await self._root_activity(thread.thread_id)
        goal = None if thread.read_model is None else thread.read_model.goal
        if goal is not None and goal.active and activity.state is RootActivityState.inactive:
            # An active checkpoint left by an interrupted process is not liveness.
            pending = thread.read_model is not None and thread.read_model.deferred_requests is not None
            goal = goal.model_copy(update={"status": "suspended" if pending else "unverified_stop"})
        execution = thread.last_execution
        if (
            execution is not None
            and execution.status in {"preparing", "running"}
            and (activity.receipt_id != execution.execution_id)
        ):
            # Another App may still own this attempt. Absence of local authority
            # proves neither success nor failure; never mutate shared storage here.
            execution = execution.model_copy(
                update={
                    "status": "unknown",
                    "error_code": "execution_outcome_unknown",
                    "error_message": "No terminal outcome was saved. This App cannot verify whether the execution stopped or is still running elsewhere. Inspect the conversation before retrying.",
                }
            )
        return ThreadSummary(
            memory_scope=thread.memory_scope,
            app_id=thread.app_id,
            app_key=thread.app_key,
            hidden=thread.hidden,
            role="coordinator" if coordinator else "worker" if owner is not None else "ordinary",
            auto_followup=coordinator.auto_followup if coordinator else None,
            unarchived_worker_count=worker_count,
            thread_id=thread.thread_id,
            coordinator_thread_id=owner,
            parent_thread_id=thread.parent_thread_id,
            created_at=thread.created_at,
            updated_at=thread.updated_at,
            metadata_version=thread.metadata_version,
            title=thread.title,
            excerpt=thread.excerpt,
            activity_at=thread.activity_at,
            touched_at=thread.touched_at,
            archived=thread.archived,
            starred=thread.starred,
            pinned=thread.pinned,
            pinned_at=thread.pinned_at,
            unread=False if owner is not None else thread.unread,
            read_state_version=thread.read_state_version,
            configuration=configuration,
            continuation_state="initial" if thread.continuation is None else "selected",
            root_activity=activity,
            completion=thread.completion,
            last_execution=execution,
            goal=goal,
        )

    async def _acp_session_state(self, thread_id: str) -> AcpSessionState | None:
        raw = await self._store.threads.acp_state(thread_id)
        return AcpSessionState.model_validate_json(raw) if raw is not None else None

    async def context_usage(
        self,
        thread_id: str,
        *,
        active_composition: ResolvedRunComposition | None = None,
        active_run_id: str | None = None,
        acp_live_context: tuple[bool, tuple[int, int] | None] = (False, None),
        acp_live_peer: tuple[PeerSessionCost | None, PeerUsageCoverage | None, str | None] = (None, None, None),
    ) -> ContextUsageView:
        thread = await self._store.threads.get(thread_id)
        if thread is None:
            raise ThreadError("Session does not exist.", code="thread_missing")
        observed = None
        latest = None
        composition = active_composition
        if active_run_id is not None:
            observed = await self._store.usage.latest_root_request(thread_id=thread_id, run_id=active_run_id)
        if observed is None and thread.continuation is not None:
            inspection = await self.inspection(thread)
            if composition is None:
                assert inspection.run_composition is not None
                composition = await self._store.objects.read_model(inspection.run_composition, ResolvedRunComposition)
            latest = inspection.latest_request_tokens
            # A newly seeded context may contain instructions but no measured response.
            if not inspection.context_empty and (active_composition is None or latest is not None):
                observed = await self._store.usage.latest_root_request(thread_id=thread_id)
        # Older Bot continuations can still refer to an ACP composition.
        acp_agent = thread.configuration.agent_source.kind == "acp_agent" or (
            thread.configuration.agent_source.kind == "bot"
            and composition is not None
            and isinstance(composition.root, ResolvedAcpNode)
        )
        if acp_agent:
            live_authoritative, live_window = acp_live_context
            cost, coverage, tier = acp_live_peer
            saved = await self._acp_session_state(thread_id)
            window = live_window if live_authoritative else (saved.context_window if saved else None)
            used, size = window if window is not None else (None, None)
            return ContextUsageView(
                thread_id=thread_id,
                latest_request_tokens=used,
                context_window=size,
                peer_reported_session_cost=cost or (saved.peer_reported_session_cost if saved else None),
                peer_usage_coverage=coverage or (saved.peer_usage_coverage if saved else None),
                peer_tier=tier,
            )
        if composition is None:
            return ContextUsageView(thread_id=thread_id)
        if observed is not None:
            latest = observed.request_usage.input_tokens + observed.request_usage.output_tokens
        model = composition.root.model
        if model is None:
            return ContextUsageView(thread_id=thread_id)
        from a13n_harness_ui.model_thinking import summarize_thinking

        thinking = model.thinking_override if model.thinking_override is not None else model.settings.get("thinking")
        usage = observed.request_usage if observed else None
        return ContextUsageView(
            thread_id=thread_id,
            latest_request_tokens=latest,
            record_id=observed.record_id if observed else None,
            input_audio_tokens=usage.input_audio_tokens if usage else None,
            context_breakdown=observed.context_breakdown if observed else None,
            input_tokens=usage.input_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            context_window=(
                None if model.model_characteristics is None else model.model_characteristics.context_window_tokens
            ),
            model_id=model.model_id,
            thinking=thinking if isinstance(thinking, (str, bool)) else None,
            thinking_summary=summarize_thinking(model.route, model.settings),
        )

    async def inspection(self, thread: Thread) -> ThreadInspection:
        _, header = await self._inspection_header(thread)
        return ThreadInspection.model_validate_json(header.metadata_json)

    async def _inspection_entries(
        self, thread_id: str, source_id: str, positions: tuple[int, ...]
    ) -> tuple[TranscriptEntry, ...]:
        values = await self._store.inspections.entries(thread_id, source_id, positions)
        return await to_thread.run_sync(lambda: tuple(TranscriptEntry.model_validate_json(value) for value in values))

    async def _inspection_source(self, thread: Thread) -> tuple[str, ChildExecutionHead | None]:
        child = (
            await self._store.child_executions.latest_checkpoint_for_child(thread.thread_id)
            if thread.parent_thread_id is not None
            else None
        )
        reference = child.selected_checkpoint if child else thread.continuation
        return reference.logical_digest if reference else f"initial:{thread.initial_state.logical_digest}", child

    async def _inspection_header(
        self, thread: Thread, expected_source: str | None = None, cursor_source: str | None = None
    ) -> tuple[Thread, InspectionHeader]:
        def check_source(source: str) -> None:
            if expected_source is not None and expected_source != source:
                raise ThreadError("The selected history changed.", code="thread_history_continuation_changed")
            if cursor_source is not None and cursor_source != source:
                raise ThreadError("Cursor belongs to another history.", code="thread_history_cursor_mismatch")

        thread_id = thread.thread_id
        source, _ = await self._inspection_source(thread)
        check_source(source)
        if (header := await self._store.inspections.header(thread_id, source)) is not None:
            return thread, header

        lock = self._inspection_loads.setdefault(thread_id, Lock())
        async with lock:
            started = monotonic()
            rebuilt: InspectionData | None = None
            for attempt in range(3):
                thread = await self._required_thread(thread_id)
                source, child = await self._inspection_source(thread)
                # After doing expensive work, finish repairing the current source
                # even when the initiating reader must re-anchor.
                if attempt == 0:
                    check_source(source)
                if (header := await self._store.inspections.header(thread_id, source)) is not None:
                    check_source(source)
                    return thread, header
                try:
                    rebuilt = await self._rebuild_inspection(thread, source, child, rebuilt)
                except StoreConflictError:
                    continue
                if await self._store.inspections.publish(thread_id, source, rebuilt):
                    get_logger(__name__).info(
                        "Rebuilt transcript index",
                        extra={
                            "thread_id": thread_id,
                            "duration_ms": round((monotonic() - started) * 1000),
                        },
                    )
                    check_source(source)
                    return thread, InspectionHeader(
                        source,
                        rebuilt.entry_offset + len(rebuilt.entries),
                        rebuilt.turn_offset + len(rebuilt.turns),
                        rebuilt.metadata_json,
                    )
            raise ThreadError("The selected history changed.", code="thread_history_continuation_changed")

    async def _rebuild_inspection(
        self, thread: Thread, source: str, child: ChildExecutionHead | None, previous: InspectionData | None
    ) -> InspectionData:
        if child is not None:
            stored = await self._store.read_child_checkpoint(child)
            if stored.child_thread_id != thread.thread_id or stored.execution_id != child.execution_id:
                raise ThreadError("Child checkpoint identity is invalid.", code="thread_continuation_incompatible")
            prefix = await self._store.inspections.sealed_prefix(thread.thread_id)
            return await to_thread.run_sync(
                partial(
                    build_thread_inspection,
                    thread,
                    stored,
                    source_id=source,
                    child_succeeded=child.status == "succeeded",
                    indexed_child_prefix=prefix,
                )
            )
        if thread.continuation is None:
            initial = await self._store.objects.read_model(thread.initial_state, StoredThreadInitialState)
            return await to_thread.run_sync(build_thread_inspection, thread, initial)

        continuation = await self._store.read_continuation(thread.thread_id, thread.continuation, include_display=True)
        archive = continuation.display
        if archive is None or archive.prefix is None:
            return await to_thread.run_sync(build_thread_inspection, thread, continuation)
        digest = archive.prefix.logical_digest
        if await self._store.inspections.sealed_prefix(thread.thread_id) == digest:
            return await to_thread.run_sync(build_thread_inspection, thread, continuation)
        if previous is not None and previous.entry_offset == 0 and previous.sealed_prefix_digest == digest:
            tail = await to_thread.run_sync(build_thread_inspection, thread, continuation)
            return replace(
                tail,
                entry_offset=0,
                turn_offset=0,
                entries=previous.entries[: tail.entry_offset] + tail.entries,
                turns=previous.turns[: tail.turn_offset] + tail.turns,
            )
        windows = await read_display_windows(self._store.objects, archive)
        return await to_thread.run_sync(partial(build_thread_inspection, thread, continuation, windows=windows))


def project_task(task: Task) -> TaskView:
    return TaskView(
        task_id=task.id,
        version=task.version,
        subject=task.subject,
        active_form=task.active_form,
        status=task.status,
        owner=task.owner,
        blocks=task.blocks,
        blocked_by=task.blocked_by,
    )


def project_task_page(state: TaskState | None, continuation_id: str | None = None) -> TaskPage:
    if state is None:
        return TaskPage(continuation_id=continuation_id, available=False)
    ordered = sorted(state.tasks.values(), key=lambda item: int(item.id.removeprefix("task-")))
    return TaskPage(
        continuation_id=continuation_id,
        version=state.version,
        tasks=tuple(project_task(task) for task in ordered[:256]),
        total=len(ordered),
        omitted=max(0, len(ordered) - 256),
    )


def project_note_page(values: Mapping[str, str], continuation_id: str | None = None) -> NotePage:
    visible: list[NoteView] = []
    size = 0
    for key, value in sorted(values.items()):
        cost = len(key.encode()) + len(value.encode())
        if len(visible) >= 256 or size + cost > 256 * 1024:
            break
        visible.append(NoteView(key=key, value=value))
        size += cost
    return NotePage(
        continuation_id=continuation_id,
        notes=tuple(visible),
        total=len(values),
        omitted=len(values) - len(visible),
    )


def project_working_state(working: WorkingState, continuation_id: str | None = None) -> tuple[TaskPage, NotePage]:
    """Bound the same work details for saved inspection and current observation."""
    return (
        project_task_page(working.tasks if working.task_mode == "embedded" else None, continuation_id),
        project_note_page(working.notes, continuation_id),
    )


def build_thread_inspection(
    thread: Thread,
    stored: Continuation | StoredThreadInitialState | StoredChildCheckpoint,
    *,
    source_id: str | None = None,
    child_succeeded: bool = False,
    indexed_child_prefix: str | None = None,
    windows: list[DisplayHistory] | None = None,
    messages: Sequence[ModelMessage] | None = None,
) -> InspectionData:
    """Project once off-loop, then read bounded indexed rows across process restarts."""
    state = stored.harness_state
    if state.thread_id != thread.thread_id:
        raise ThreadError("Thread state belongs to another Thread.", code="thread_continuation_incompatible")
    display = stored.display_history if isinstance(stored, Continuation) else None
    model_history = tuple(messages) if messages is not None else state.message_history
    from a13n_harness_ui.display_history import import_display_history

    archive = stored.display if isinstance(stored, Continuation) else None
    entry_offset = archive.entry_offset if archive else 0
    turn_offset = archive.turn_offset if archive else 0
    prefix_digest = archive.prefix.logical_digest if archive and archive.prefix else None
    if isinstance(stored, StoredChildCheckpoint):
        inputs = _transcript_inputs(model_history)
        if inputs and (boundary := inputs[-1][0]) > 0:
            # Child checkpoints store native messages. Verify the content before
            # the final input across resumes, context replacement and compaction.
            prefix_digest = hashlib.sha256(encode_messages(model_history[:boundary])).hexdigest()
            if prefix_digest == indexed_child_prefix:
                entry_offset, turn_offset = boundary, len(inputs) - 1
    if display is None:
        display = import_display_history(model_history[entry_offset:], position_offset=entry_offset)
    if isinstance(stored, StoredChildCheckpoint) and stored.terminal and child_succeeded:
        final = next(
            (
                index
                for index in range(len(model_history) - 1, -1, -1)
                if isinstance(model_history[index], ModelResponse)
            ),
            None,
        )
        if final is not None:
            display = display.model_copy(update={"completed": (*display.completed, f"import:{final}")})

    continuation_id = (
        source_id
        if isinstance(stored, StoredChildCheckpoint)
        else thread.continuation.logical_digest
        if thread.continuation
        else None
    )
    notes = NotePage(continuation_id=continuation_id)
    tasks = TaskPage(continuation_id=continuation_id)
    entry = state.agent_context_state.get(WORKING_STATE_CAPABILITY_ID)
    if entry is not None and continuation_id is not None:
        working = WorkingState.model_validate(entry.data)
        tasks, notes = project_working_state(working, continuation_id)
    metadata = ThreadInspection(
        context_empty=not model_history,
        run_composition=stored.run_composition if isinstance(stored, (Continuation, StoredChildCheckpoint)) else None,
        latest_request_tokens=next(
            (
                message.usage.total_tokens
                for message in reversed(model_history)
                if isinstance(message, ModelResponse) and message.usage.total_tokens > 0
            ),
            None,
        ),
        notes=notes,
        tasks=tasks,
    )
    if windows is not None:
        entry_offset = turn_offset = 0
    entries: list[str] = []
    turns: list[InspectionTurn] = []
    for window in windows or [display]:
        projected, boundaries = _inspection_rows(window, entry_offset + len(entries))
        entries.extend(projected)
        turns.extend(boundaries)
    return InspectionData(
        entry_offset=entry_offset,
        turn_offset=turn_offset,
        sealed_prefix_digest=prefix_digest,
        metadata_json=metadata.model_dump_json(),
        entries=tuple(entries),
        turns=tuple(turns),
    )


def _inspection_rows(display: DisplayHistory, entry_offset: int) -> tuple[tuple[str, ...], tuple[InspectionTurn, ...]]:
    from a13n_harness_ui.display_projection import display_entries, display_turns

    entries = tuple(
        entry.model_copy(update={"position": entry.position + entry_offset}).model_dump_json()
        for entry in display_entries(display)
    )
    turns = tuple(
        turn.model_copy(
            update={
                "content_revision": hashlib.sha256(
                    ("[" + ",".join(entries[turn.input_position : turn.end_position]) + "]").encode()
                ).hexdigest(),
                "input_position": turn.input_position + entry_offset,
                "end_position": turn.end_position + entry_offset,
                "final_position": None if turn.final_position is None else turn.final_position + entry_offset,
                "output_position": None if turn.output_position is None else turn.output_position + entry_offset,
                "app_positions": tuple(position + entry_offset for position in turn.app_positions),
            }
        )
        for turn in display_turns(display)
    )
    return entries, tuple(
        InspectionTurn(turn.turn_id, turn.input_position, turn.end_position, turn.model_dump_json()) for turn in turns
    )


def _additional_input_count(messages: tuple[ModelMessage, ...]) -> int:
    identities: set[tuple[str, str | int]] = set()
    for position, message in enumerate(messages):
        metadata = message.metadata or {}
        if (
            not isinstance(message, ModelRequest)
            or "a13n.steering-run" not in metadata
            or metadata.get("a13n.context")
            or metadata.get("a13n.steering-source") in ACTIVITY_SOURCES
        ):
            continue
        visible = [
            projected[1]
            for item in request_input_content(message)
            if (projected := project_input_content(item)) is not None
            and projected[1].display
            and (projected[1].model_extra or {}).get("a13n.steering-source") not in ACTIVITY_SOURCES
        ]
        if not visible:
            continue
        identity = metadata.get("a13n.steering-input")
        source = next((part.source_id for part in visible if part.source_id), None)
        if isinstance(identity, str):
            identities.add(("input", identity))
        elif source:
            identities.add(("source", source))
        else:
            # Legacy steering has no input identity; each request is one submission.
            identities.add(("request", position))
    return len(identities)


def _transcript_inputs(history: tuple[ModelMessage, ...], position_offset: int = 0) -> list[tuple[int, str, str]]:
    inputs: list[tuple[int, str, str]] = []
    for position, message in enumerate(history):
        metadata = message.metadata or {}
        if not isinstance(message, ModelRequest) or "a13n.steering-run" in metadata or metadata.get("a13n.context"):
            continue
        content = request_input_content(message)
        preview = input_excerpt(content)
        if not preview:
            continue
        source = next(
            (
                projected[1].source_id
                for item in content
                if (projected := project_input_content(item)) is not None
                and projected[1].display
                and projected[1].source_id
            ),
            None,
        )
        inputs.append((position, source or f"entry:{position_offset + position}", excerpt_text(preview, 512)))
    return inputs


def _transcript_turns(
    history: tuple[ModelMessage, ...],
    completed: tuple[int, ...] = (),
    *,
    position_offset: int = 0,
) -> tuple[TranscriptTurn, ...]:
    """Project input boundaries from retained native metadata, never text matching."""
    inputs = _transcript_inputs(history, position_offset)
    turns: list[TranscriptTurn] = []
    completed_set = set(completed)
    for index, (position, identity, preview) in enumerate(inputs):
        end = inputs[index + 1][0] if index + 1 < len(inputs) else len(history)
        # Completion is recorded only by successful saved execution. A later
        # resume/checkpoint makes an old result provisional, not a completed turn.
        final_position = end - 1 if end - 1 in completed_set else None
        messages = history[position:end]
        closing = messages[-1]
        # A readable closing response is not proof of successful execution.
        # Legacy histories lack completion markers, but must not lose their answer
        # when execution details are manually collapsed or paged separately.
        output_position = (
            end - 1
            if isinstance(closing, ModelResponse)
            and closing.state == "complete"
            and not (closing.metadata or {}).get("a13n.context")
            and (closing.metadata or {}).get("keep") != "compact"
            and not any(isinstance(part, (ToolCallPart, NativeToolCallPart)) for part in closing.parts)
            and any(isinstance(part, TextPart) and part.content.strip() for part in closing.parts)
            else None
        )
        if final_position is not None:
            output_position = final_position
        output_preview = (
            excerpt_text(" ".join(part.content for part in closing.parts if isinstance(part, TextPart)), 512)
            if output_position is not None
            else None
        )
        turns.append(
            TranscriptTurn(
                turn_id=identity,
                input_position=position,
                end_position=end,
                final_position=final_position,
                output_position=output_position,
                output_preview=output_preview,
                app_positions=tuple(
                    position + offset
                    for offset, message in enumerate(messages)
                    if any(isinstance(part, ToolReturnPart) and app_references(part) for part in message.parts)
                ),
                preview=preview,
                timestamp=history[position].timestamp,
                tool_count=sum(
                    isinstance(part, (ToolCallPart, NativeToolCallPart))
                    for message in messages
                    for part in message.parts
                ),
                steering_count=_additional_input_count(messages),
            )
        )
    return tuple(turns)


def _nonblank(value: str | bool | None) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _saved_acp_option_display(saved: AcpSessionState) -> tuple[str | None, str | None, str | None]:
    model_key = saved.display_option_ids.get("model") or "model"
    model_id = _nonblank(saved.options.get(model_key))
    model_name = _nonblank(saved.option_labels.get(model_key)) or model_id
    thinking_key = saved.display_option_ids.get("thinking")
    if thinking_key is None:
        thinking_key = (
            "thought_level"
            if _nonblank(saved.options.get("thought_level")) is not None
            else "reasoning_effort"
            if _nonblank(saved.options.get("reasoning_effort")) is not None
            else None
        )
    thinking_summary = (
        _nonblank(saved.option_labels.get(thinking_key)) or _nonblank(saved.options.get(thinking_key))
        if thinking_key is not None and _nonblank(saved.options.get(thinking_key)) is not None
        else None
    )
    return model_name, model_id, thinking_summary


def _acp_option_display(options: tuple[AcpOption, ...]) -> tuple[str | None, str | None, str | None]:
    model = next((item for item in options if item.is_model), None)
    thinking = next(
        (
            item
            for item in options
            if item.category == "thought_level" or item.id in {"thought_level", "reasoning_effort"}
        ),
        None,
    )
    model_id = _nonblank(model.value) if model is not None else None
    return _acp_option_label(model), model_id, _acp_option_label(thinking)


def _acp_option_label(option: AcpOption | None) -> str | None:
    if option is None or (value := _nonblank(option.value)) is None:
        return None
    return next((_nonblank(choice.name) or value for choice in option.choices if choice.value == value), value)


def _effective_view(
    configuration: ThreadConfiguration,
    source: LoadedHarnessUiConfiguration | None,
    owner: ThreadConfiguration | None,
) -> ThreadConfigurationView:
    try:
        return _configuration(resolve_working_directories(configuration, source, owner=owner))
    except ThreadError:
        return _configuration(configuration).model_copy(update={"working_directories_available": False})


def _configuration(value: ResolvedThreadConfiguration) -> ThreadConfigurationView:
    return ThreadConfigurationView(
        version=value.version,
        project_id=value.project_id,
        agent_source=AgentSourceView.from_stored(value.agent_source),
        default_model_id=value.default_model_id,
        model_controls=value.model_controls,
        working_directory_mode=value.working_directory_mode,
        local_roots=value.local_roots,
        environment_profile_id=value.environment_profile_id,
        environment_bindings=value.environment_bindings,
        default_environment=value.default_environment,
        harness_plugin_ids=value.harness_plugin_ids,
        environment_run_extension_ids=value.environment_run_extension_ids,
        mcp_server_ids=value.mcp_server_ids,
    )


def _normalize_query(query: str | None) -> str | None:
    if query is None:
        return None
    if len(query) > 512:
        raise ThreadError("Thread query is too large.", code="thread_query_invalid")
    normalized = query.strip().casefold()
    return normalized or None


def _encode_cursor(value: BaseModel) -> str:
    payload = value.model_dump_json().encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor[CursorT: BaseModel](
    value: str,
    model: type[CursorT],
    *,
    code: str,
) -> CursorT:
    if not value or len(value) > _MAX_CURSOR_BYTES * 2:
        raise ThreadError("Cursor is invalid.", code=code)
    try:
        padded = value + "=" * (-len(value) % 4)
        payload = base64.b64decode(padded, altchars=b"-_", validate=True)
        if len(payload) > _MAX_CURSOR_BYTES:
            raise ValueError("cursor is too large")
        return model.model_validate_json(payload, strict=True)
    except (ValueError, UnicodeDecodeError, ValidationError) as exc:
        raise ThreadError("Cursor is invalid.", code=code) from exc


def _message_entry(position: int, message: ModelMessage, *, thread: Thread | None = None) -> TranscriptEntry:
    if isinstance(message, ModelRequest):
        parts = tuple(
            part
            for index, source in enumerate(message.parts)
            for part in _request_parts(
                source, prompt_content(message, index) if isinstance(source, UserPromptPart) else None
            )
        )
        if (message.metadata or {}).get("a13n.context") == "handoff":
            # The owned handoff request contains the summary first, followed by
            # internal restoration instructions. Retained user requests are separate.
            summary_seen = False
            projected: list[TranscriptPart] = []
            for part in parts:
                if part.kind == "user" and not summary_seen:
                    projected.append(
                        part.model_copy(
                            update={
                                "metadata": ContentMetadata.from_native(
                                    {
                                        **part.metadata.model_dump(),
                                        "a13n.context": "handoff",
                                    }
                                )
                            }
                        )
                    )
                    summary_seen = True
                else:
                    projected.append(part.model_copy(update={"metadata": ContentMetadata(display=False)}))
            parts = tuple(projected)
        return TranscriptEntry(
            position=position,
            message_kind="request",
            timestamp=message.timestamp,
            parts=parts,
        )
    if isinstance(message, ModelResponse):
        if (message.metadata or {}).get("keep") == "compact":
            return TranscriptEntry(
                position=position,
                message_kind="response",
                timestamp=message.timestamp,
                parts=tuple(
                    _response_part(part).model_copy(
                        update={
                            **(
                                {
                                    "text": part.content,
                                    "text_truncated": False,
                                    "citations": project_citations(part.citations, text_length=len(part.content)),
                                }
                                if isinstance(part, TextPart)
                                else {}
                            ),
                            "metadata": ContentMetadata.from_native(
                                {
                                    "a13n.context": "compaction",
                                    **(
                                        {"operation_id": message.metadata["operation_id"]}
                                        if message.metadata and "operation_id" in message.metadata
                                        else {}
                                    ),
                                }
                            ),
                        }
                    )
                    for part in message.parts
                ),
            )
        return TranscriptEntry(
            position=position,
            message_kind="response",
            timestamp=message.timestamp,
            parts=tuple(_response_part(part) for part in message.parts),
        )
    raise ThreadError("Thread history contains an unsupported message.", code="thread_history_invalid")


def _request_parts(part: object, content_items: list[ContentItem] | None = None) -> tuple[TranscriptPart, ...]:
    if isinstance(part, (InstructionBaselinePart, InstructionDeltaPart)):
        return ()
    if isinstance(part, SystemPromptPart):
        return (TranscriptPart(kind="system", text=_bounded_text(part.content)),)
    if isinstance(part, UserPromptPart):
        return tuple(
            TranscriptPart(
                kind="media" if metadata.media else "user",
                text=content
                if isinstance(content, str) and (metadata.model_extra or {}).get("a13n.context") == "handoff"
                else _bounded_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)),
                metadata=metadata.model_copy(deep=True),
            )
            for item in (content_items if content_items is not None else user_prompt_content(part))
            if (projected := project_input_content(item)) is not None
            for content, metadata in (projected,)
        )
    if isinstance(part, ToolReturnPart):
        execution_value = tool_execution_value(part.content, part.metadata)
        content = tool_result_content(execution_value)
        parts = [item.model_dump(mode="json", by_alias=True) for item in content] if isinstance(content, list) else []
        value, omitted = _bounded_json(parts if isinstance(content, list) else execution_value)
        retry_text = (
            (part.content if isinstance(part.content, str) else "Tool input validation failed.")
            if part.outcome == "retried"
            else None
        )
        return (
            TranscriptPart(
                kind="retry" if retry_text is not None else "tool_result",
                text=_bounded_text(retry_text) if retry_text is not None else None,
                text_truncated=retry_text is not None and len(retry_text) > TRANSCRIPT_TEXT_LIMIT,
                tool_name=part.tool_name,
                tool_call_id=part.tool_call_id,
                outcome=part.outcome,
                applied_edit=applied_edit(part),
                tool_images=tool_images(part),
                mcp_apps=app_references(part),
                tool_image_unavailable=tool_image_unavailable(part),
                content_parts=tuple(parts) if not omitted else (),
                value=None if isinstance(content, list) else value,
                value_omitted=omitted,
            ),
        )
    if isinstance(part, RetryFeedbackPart):
        text = part.content if isinstance(part.content, str) else "Model output validation failed."
        return (
            TranscriptPart(kind="retry", text=_bounded_text(text), text_truncated=len(text) > TRANSCRIPT_TEXT_LIMIT),
        )
    if isinstance(part, RetryPromptPart):
        text = part.content if isinstance(part.content, str) else "Tool input validation failed."
        return (
            TranscriptPart(
                kind="retry",
                text=_bounded_text(text),
                text_truncated=len(text) > TRANSCRIPT_TEXT_LIMIT,
                tool_name=part.tool_name,
                tool_call_id=part.tool_call_id,
            ),
        )
    return (TranscriptPart(kind="other", text=type(part).__name__),)


def _response_part(part: object) -> TranscriptPart:
    if isinstance(part, TextPart):
        truncated = len(part.content) > TRANSCRIPT_TEXT_LIMIT
        return TranscriptPart(
            kind="assistant",
            text=_bounded_text(part.content),
            text_truncated=truncated,
            citations=project_citations(
                part.citations, text_length=TRANSCRIPT_PREFIX_LIMIT if truncated else len(part.content)
            ),
        )
    if isinstance(part, ThinkingPart):
        return TranscriptPart(kind="thinking", text=_bounded_text(part.content))
    if isinstance(part, NativeToolReturnPart):
        value, omitted = _bounded_json(part.content)
        return TranscriptPart(
            kind="tool_result",
            tool_name=part.tool_name,
            tool_call_id=part.tool_call_id,
            provider=part.provider_name or "provider",
            outcome=part.outcome,
            value=value,
            value_omitted=omitted,
        )
    if isinstance(part, (ToolCallPart, NativeToolCallPart)):
        value, omitted = _bounded_json(part.args)
        return TranscriptPart(
            kind="tool_call",
            provider=(part.provider_name or "provider") if isinstance(part, NativeToolCallPart) else None,
            tool_name=part.tool_name,
            tool_call_id=part.tool_call_id,
            value=value,
            value_omitted=omitted,
        )
    return TranscriptPart(kind="other", text=type(part).__name__)


def _bounded_text(value: str) -> str:
    if len(value) <= TRANSCRIPT_TEXT_LIMIT:
        return value
    return value[:TRANSCRIPT_PREFIX_LIMIT] + TRANSCRIPT_TRUNCATION


def _bounded_json(value: object) -> tuple[JsonValue | None, bool]:
    try:
        projected = _JSON_ADAPTER.validate_python(value)
        encoded = json.dumps(projected, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, ValidationError):
        return None, True
    if len(encoded) > _MAX_JSON_BYTES:
        return None, True
    return projected, False


def _deferred_requests(value: object | None) -> tuple[DeferredRequestView, ...]:
    if value is None:
        return ()
    if not isinstance(value, DeferredToolRequests):
        raise ThreadError("Stored deferred requests are invalid.", code="thread_continuation_incompatible")
    projected: list[DeferredRequestView] = []
    for request in (entry.target_call for entry in value.calls):
        projected.append(_deferred_request(value, request, kind="external"))
    for request in (entry.target_call for entry in value.approvals):
        projected.append(_deferred_request(value, request, kind="approval"))
    return tuple(projected)


def _deferred_request(
    requests: DeferredToolRequests,
    request: ToolCallPart,
    *,
    kind: Literal["approval", "external"],
) -> DeferredRequestView:
    arguments, arguments_omitted = _bounded_json(request.args)
    metadata, metadata_omitted = _bounded_metadata(requests.metadata.get(request.tool_call_id))
    return DeferredRequestView(
        request_id=request.tool_call_id,
        kind=kind,
        tool_name=request.tool_name,
        arguments=arguments,
        arguments_omitted=arguments_omitted,
        metadata=metadata,
        metadata_omitted=metadata_omitted,
    )


def _bounded_metadata(value: object | None) -> tuple[dict[str, JsonValue] | None, bool]:
    if value is None:
        return None, False
    projected, omitted = _bounded_json(value)
    if omitted or not isinstance(projected, dict):
        return None, True
    return projected, False


__all__ = ["ActiveThreadIdsLookup", "RootActivityBatchLookup", "RootActivityLookup", "ThreadProjectionService"]
