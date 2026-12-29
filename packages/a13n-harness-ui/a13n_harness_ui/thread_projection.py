"""Detached Thread, Project, continuation, and transcript projections."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import AsyncExitStack, aclosing, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, TypedDict, Unpack

from a13n_harness import DeferredToolRequests
from a13n_harness.acp import acp_host_tool_turn_id
from a13n_harness.capabilities.working_state import Task, TaskState, WorkingState
from a13n_stream_protocol.display import Item
from anyio import to_thread
from pydantic import BaseModel, Field, JsonValue, ValidationError
from pydantic_ai.messages import (
    ToolCallPart,
)

from a13n_harness_ui.acp_saved_selection import saved_acp_selection_matches
from a13n_harness_ui.acp_sessions import (
    AcpOption,
    AcpSessions,
    AcpSessionState,
    acp_model_needs_discovery,
    acp_options_scope,
)
from a13n_harness_ui.composition import CompositionAcceptanceService
from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedRunComposition
from a13n_harness_ui.configuration.models import LoadedHarnessUiConfiguration
from a13n_harness_ui.display_history import DisplayHistory
from a13n_harness_ui.environment_profiles import FULL_CONTROL_PROFILE_ID
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.mcp_apps.models import AppReference
from a13n_harness_ui.storage import (
    LocalStore,
    Thread,
)
from a13n_harness_ui.storage.continuations import ContinuationDisplayV3, PagedDisplay
from a13n_harness_ui.storage.contracts import (
    Coordinator,
    ResolvedThreadConfiguration,
    ThreadConfiguration,
)
from a13n_harness_ui.storage.display import read_display_windows, resolve_turn
from a13n_harness_ui.storage.display_pages import (
    DisplayPage,
    DisplaySpan,
    DisplayTurn,
    read_page,
    read_span,
    read_value,
    resolve_input_turn,
    restore_turn_overlays,
)
from a13n_harness_ui.storage.objects import ImmutableObjectStore
from a13n_harness_ui.surfaces import (
    AgentSourceView,
    ContextUsageView,
    DeferredRequestView,
    InputHistoryEntry,
    InputHistoryPage,
    InputPreview,
    InputPreviewPage,
    NotePage,
    NoteView,
    PeerSessionCost,
    PeerUsageCoverage,
    PendingPromptView,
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
    TranscriptTurn,
)
from a13n_harness_ui.thread_files import ThreadFiles
from a13n_harness_ui.transcript_entries import bounded_json
from a13n_harness_ui.working_directories import resolve_working_directories

_MAX_CURSOR_BYTES = 3072
_PREDICTION_RECENT_CANDIDATES = 160
_ROOT_INACTIVE = RootActivityView(state=RootActivityState.inactive)
type RootActivityLookup = Callable[[str], Awaitable[RootActivityView]]
type RootActivityBatchLookup = Callable[[tuple[str, ...]], Awaitable[Mapping[str, RootActivityView]]]
type ActiveThreadIdsLookup = Callable[[], Awaitable[tuple[str, ...]]]


def _unverified_execution(thread: Thread, activity: RootActivityView) -> bool:
    execution = thread.last_execution
    return (
        execution is not None
        and execution.status in {"preparing", "running"}
        and activity.receipt_id != execution.execution_id
    )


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


type _InputMode = Literal["all", "navigation", "previews"]


class _InputCursor(SurfaceModel):
    mode: _InputMode = "all"
    thread_id: str
    continuation_id: str
    position: int = Field(ge=0)


class _InputHistoryCursor(SurfaceModel):
    kind: Literal["input_history"] = "input_history"
    thread_id: str
    history_revision: int = Field(ge=0)
    position: int = Field(ge=0)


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
        is_waiting_goal: Callable[[str, str], bool] | None = None,
        retention_busy: Callable[[], frozenset[str]] = frozenset,
        retention_pending_delivery: Callable[[str], Awaitable[bool]] | None = None,
    ) -> None:
        self._store = store
        self._configurations = configurations
        self._acp_sessions = acp_sessions
        self._thread_files = thread_files
        self._root_activity = root_activity
        self._root_activities = root_activities
        self._active_thread_ids = active_thread_ids
        self._is_waiting_goal = is_waiting_goal
        self._retention_busy = retention_busy
        self._retention_pending_delivery = retention_pending_delivery

    async def get_thread(self, thread_id: str) -> ThreadSummary:
        _, summary = await self._thread_with_summary(thread_id)
        return summary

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
        cache_activity: bool = False,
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
            cache_activity=cache_activity,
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
        self,
        thread_ids: tuple[str, ...],
        *,
        memory: bool = False,
        include_hidden: bool = True,
        cache_activity: bool = False,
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
            cache_activity=cache_activity,
        )
        return stored

    async def lookup_threads(self, thread_ids: tuple[str, ...], *, memory: bool = False) -> ThreadPage:
        stored = await self.lookup_thread_records(thread_ids, memory=memory)
        return ThreadPage(threads=await self.summarize_records(stored), total=len(stored))

    async def summarize_records(
        self, records: Sequence[Thread], *, generation: LoadedHarnessUiConfiguration | None = None
    ) -> tuple[ThreadSummary, ...]:
        if not records:
            return ()
        thread_ids = tuple(item.thread_id for item in records)
        activities = {} if self._root_activities is None else await self._root_activities(thread_ids)
        observations = [await self._observe_execution(item, activities.get(item.thread_id)) for item in records]
        owners, coordinators, worker_counts = await self._store.threads.roles(thread_ids)
        source = (
            (generation if generation is not None else await self._configurations.current())
            if any(item.configuration.working_directory_mode != "custom" for item, _ in observations)
            else None
        )
        owner_configurations = await self._store.threads.configurations_for(
            {
                owners[item.thread_id]
                for item, _ in observations
                if item.configuration.working_directory_mode == "coordinator" and item.thread_id in owners
            }
        )
        deadlines = await self._retention_deadlines(records)
        return tuple(
            self._summary(
                item,
                auto_delete_at=deadlines.get(item.thread_id),
                configuration=_effective_view(
                    item.configuration, source, owner_configurations.get(owners.get(item.thread_id, ""))
                ),
                activity=activity,
                owner=owners.get(item.thread_id),
                coordinator=coordinators.get(item.thread_id),
                worker_count=worker_counts.get(item.thread_id, 0),
            )
            for item, activity in observations
        )

    async def detail(
        self,
        thread_id: str,
        *,
        acp_live_peer: tuple[PeerSessionCost | None, PeerUsageCoverage | None, str | None] = (None, None, None),
        pending_prompt_scope: Literal["owner", "guest"] | None = None,
    ) -> ThreadDetail:
        from a13n_harness_ui.bot_models import BOT_THREAD_ID

        thread, summary = await self._thread_with_summary(thread_id)
        continuation_id = None
        requests: tuple[DeferredRequestView, ...] = ()
        detail_expired = False
        if thread.parent_thread_id is not None:
            child = await self._store.child_executions.latest_checkpoint_for_child(thread_id)
            if child is not None:
                detail_expired = child.detail_expired
                if child.selected_checkpoint is not None:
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
                    summary.role == "coordinator"
                    and bool(summary.unarchived_worker_count)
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
        pending_prompt = None
        if pending_prompt_scope is not None and thread.parent_thread_id is None:
            pending = await self._store.threads.get_pending_prompt(thread_id)
            if pending is not None:
                pending_prompt = PendingPromptView(
                    execution_id=pending.execution_id,
                    source_id=pending.payload.source_id,
                    parts=pending.payload.parts,
                    can_retry=pending_prompt_scope == "owner"
                    and not thread.archived
                    and summary.root_activity.state is RootActivityState.inactive
                    and pending.can_retry(summary.last_execution, continuation_id),
                )
        return ThreadDetail(
            thread=summary,
            pending_prompt=pending_prompt,
            peer_reported_session_cost=(acp_live_peer[0] or (saved.peer_reported_session_cost if saved else None))
            if is_acp
            else None,
            peer_tier=acp_live_peer[2] if is_acp else None,
            continuation_id=continuation_id,
            history_revision=thread.history_revision,
            detail_expired=detail_expired,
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
        if resource is None or configuration.environment_profile_id != FULL_CONTROL_PROFILE_ID:
            return display
        cwd = configuration.local_roots[0] if configuration.local_roots else None
        scope = acp_options_scope(resource, cwd)
        options = self._acp_sessions.live_options(thread.thread_id, scope=scope)
        model_name = model_id = thinking_summary = None
        if options is not None and not acp_model_needs_discovery(options, resource.preset):
            model_name, model_id, thinking_summary = _acp_option_display(options)
        elif (raw := await self._store.threads.acp_state(thread.thread_id)) is not None:
            saved = AcpSessionState.model_validate_json(raw)
            if await saved_acp_selection_matches(self._store, self._thread_files, thread, saved, scope):
                model_name, model_id, thinking_summary = _saved_acp_option_display(saved)
        return display.model_copy(
            update={"model_name": model_name, "model_id": model_id, "thinking_summary": thinking_summary}
        )

    async def retains_mcp_app(self, reference: AppReference) -> bool:
        """Use page-local links instead of rebuilding membership from transcript rows."""
        async with self._history(reference.thread_id) as history:
            async for page, item in history.linked("app", reference.app_id):
                if reference in await history.tool_apps(item, page):
                    return True
        return False

    async def conversation(self, thread_id: str, expected_continuation_id: str | None = None) -> TranscriptPage:
        """Compatibility page for older callers; no sparse snapshot is read."""
        return await self.transcript(thread_id=thread_id, expected_continuation_id=expected_continuation_id, limit=16)

    async def transcript(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        turn_id: str | None = None,
        before_position: int | None = None,
    ) -> TranscriptPage:
        if not 1 <= limit <= 100:
            raise ThreadError("Transcript page is outside supported bounds.", code="thread_history_page_invalid")
        decoded = _decode_cursor(cursor, _TranscriptCursor, code="thread_history_cursor_invalid") if cursor else None
        if decoded and decoded.thread_id != thread_id:
            raise ThreadError("Cursor belongs to another Thread.", code="thread_history_cursor_mismatch")
        async with self._history(
            thread_id, expected_continuation_id, decoded.continuation_id if decoded else None
        ) as history:
            continuation_id = history.source_id
            upper_bound = history.message_count
            if turn_id is not None and cursor is None:
                selected_turn = await anext(history.turns(turn_id=turn_id), None)
                if selected_turn is None:
                    raise ThreadError("Input is not in the selected history.", code="thread_history_input_missing")
                upper_bound = selected_turn.end_position
            if before_position is not None:
                if cursor is not None or not 0 <= before_position <= upper_bound:
                    raise ThreadError(
                        "Transcript position is outside the selected history.", code="thread_history_cursor_invalid"
                    )
                upper_bound = before_position
            position = max(0, upper_bound - limit)
            if decoded is not None:
                if decoded.direction == "later":
                    position = decoded.position
                    upper_bound = min(history.message_count, position + limit)
                else:
                    upper_bound = decoded.position
                    position = max(0, upper_bound - limit)
            if (
                upper_bound > history.message_count
                or position > history.message_count
                or min(position, upper_bound) < 0
            ):
                raise ThreadError(
                    "Transcript cursor is outside the selected history.", code="thread_history_cursor_invalid"
                )
            entries = await history.entries(tuple(range(position, upper_bound)))
            next_cursor = None
            if position > 0:
                next_cursor = _encode_cursor(
                    _TranscriptCursor(
                        thread_id=thread_id,
                        continuation_id=continuation_id,
                        position=position,
                    )
                )
            visible_turns = tuple([turn async for turn in history.turns(lower=position, upper=upper_bound)])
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
                    _TranscriptCursor(
                        thread_id=thread_id, continuation_id=continuation_id, position=earlier_turn_position
                    )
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
                if later_turn_position < history.message_count
                else None,
                turns=visible_turns,
                boundary_entries=await history.entries(tuple(boundaries)),
                newer_cursor=_encode_cursor(
                    _TranscriptCursor(
                        thread_id=thread_id, continuation_id=continuation_id, position=upper_bound, direction="later"
                    )
                )
                if upper_bound < history.message_count
                else None,
                completion_version=history.completion_version,
                continuation_id=continuation_id,
                entries=entries,
                total=history.message_count,
                next_cursor=next_cursor,
            )

    async def tool_execution_input(self, thread_id: str, tool_call_id: str) -> tuple[str | None, bool]:
        """Read the latest retained call with the execution tool-call identity."""
        async with self._history(thread_id) as history:
            async for page, item in history.linked("tool", tool_call_id, reverse=True):
                if edge := next((edge for edge in page.fields.get(item.id, ()) if edge.field == "arguments"), None):
                    value = await read_value(self._store.objects, edge)
                else:
                    value = item.content.get("arguments")
                omitted = item.content.get("truncated") is True and edge is None
                return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), omitted
        return None, False

    async def tool_call_turn(self, thread_id: str, tool_call_id: str) -> tuple[str, str | None]:
        """Locate a tool call in the selected history; absent after rewind or another branch."""
        async with self._history(thread_id) as history:
            async for _, item in history.linked("tool", tool_call_id, reverse=True):
                turns = await history.directory.overlays(item.ordinal, item.ordinal)
                return history.source_id, turns[0].turn_id if turns else None
            # Older unanchored ACP calls used the Run ID as the call ID itself.
            fallback = acp_host_tool_turn_id(tool_call_id) or tool_call_id
            found = await resolve_turn(history.directory, fallback)
            return history.source_id, found[1].turn_id if found else None

    async def title_entries(self, thread_id: str) -> tuple[TranscriptEntry, ...]:
        async with self._history(thread_id) as history:
            first = [position async for position in history.title_positions(limit=2)]
            last = [position async for position in history.title_positions(limit=24, reverse=True)]
            return await history.entries(tuple(sorted(set(first + last))))

    @asynccontextmanager
    async def prediction_entries(
        self, thread: Thread, *, continuation_id: str, quiet: bool
    ) -> AsyncIterator[tuple[AsyncIterator[tuple[TranscriptEntry, bool]], AsyncIterator[tuple[TranscriptEntry, bool]]]]:
        """Supply leading and recent text candidates from the same immutable display snapshot."""
        async with AsyncExitStack() as stack:
            if not quiet:
                history = await stack.enter_async_context(
                    self._history(thread.thread_id, expected_source=continuation_id)
                )
            elif (completion := thread.completion) is not None:
                display = await self._store.display_reader.completed_display(thread)
                if isinstance(display, PagedDisplay):
                    history = await self._transcript_view(completion.continuation_id, completion.version, display)
                else:
                    entries: list[tuple[TranscriptEntry, bool]] = []
                    if display is not None:
                        # Only retained pre-page histories use the compatibility projection.
                        for window in await read_display_windows(self._store.objects, display):
                            rows, turns = await to_thread.run_sync(_transcript_rows, window, len(entries))
                            scheduled = {turn.input_position for turn in turns if turn.schedule_origin is not None}
                            entries.extend((entry, entry.position in scheduled) for entry in rows)

                    async def iterate(reverse: bool = False) -> AsyncIterator[tuple[TranscriptEntry, bool]]:
                        for entry in reversed(entries[-_PREDICTION_RECENT_CANDIDATES:]) if reverse else entries:
                            yield entry

                    yield iterate(), iterate(reverse=True)
                    return
            else:
                raise ValueError("A quiet prediction requires a visible completion.")

            leading = await stack.enter_async_context(aclosing(history.prediction_entries()))
            recent = await stack.enter_async_context(aclosing(history.prediction_entries(reverse=True)))
            yield leading, recent

    async def input_previews(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 100,
    ) -> InputPreviewPage:
        source, turns, next_cursor = await self._input_page(
            thread_id, expected_continuation_id, cursor, limit, "previews", _TranscriptView.preview_turns
        )
        return InputPreviewPage(
            continuation_id=source,
            turns=tuple(
                InputPreview(turn_id=turn.turn_id, preview=turn.preview, output_preview=turn.output_preview)
                for turn in turns
            ),
            next_cursor=next_cursor,
        )

    async def input_history(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 12,
    ) -> InputHistoryPage:
        if not 1 <= limit <= 100:
            raise ThreadError("Input page is outside supported bounds.", code="thread_history_page_invalid")
        decoded = _decode_cursor(cursor, _InputHistoryCursor, code="thread_history_cursor_invalid") if cursor else None
        async with self._history(thread_id, expected_continuation_id, expand_tail=False) as history:
            if decoded and (decoded.thread_id != thread_id or decoded.history_revision != history.history_revision):
                raise ThreadError("Cursor belongs to another input history.", code="thread_history_cursor_mismatch")
            position = decoded.position if decoded else history.turn_count - 1
            if decoded and position >= history.turn_count:
                raise ThreadError("Input cursor is outside history.", code="thread_history_cursor_invalid")
            turns = []
            next_cursor = None
            async for raw_position, turn, composer_source_id in history._input_turns(position, reverse=True):
                if turn.schedule_origin is not None or turn.thread_message:
                    continue
                if len(turns) == limit:
                    next_cursor = _encode_cursor(
                        _InputHistoryCursor(
                            thread_id=thread_id, history_revision=history.history_revision, position=raw_position
                        )
                    )
                    break
                turns.append(
                    InputHistoryEntry(
                        turn_id=turn.turn_id,
                        preview=turn.preview,
                        output_preview=turn.output_preview,
                        composer_source_id=composer_source_id,
                    )
                )
            return InputHistoryPage(
                continuation_id=history.source_id,
                history_revision=history.history_revision,
                turns=tuple(turns),
                next_cursor=next_cursor,
            )

    async def transcript_inputs(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 100,
        navigation_only: bool = False,
    ) -> TranscriptInputPage:
        source, turns, next_cursor = await self._input_page(
            thread_id,
            expected_continuation_id,
            cursor,
            limit,
            "navigation" if navigation_only else "all",
            _TranscriptView.indexed_turns,
        )
        return TranscriptInputPage(continuation_id=source, turns=turns, next_cursor=next_cursor)

    async def _input_page[T: TranscriptTurn | DisplayTurn](
        self,
        thread_id: str,
        expected_continuation_id: str | None,
        cursor: str | None,
        limit: int,
        mode: _InputMode,
        read: Callable[[_TranscriptView, int], AsyncIterator[tuple[int, T]]],
    ) -> tuple[str, tuple[T, ...], str | None]:
        if not 1 <= limit <= 100:
            raise ThreadError("Input page is outside supported bounds.", code="thread_history_page_invalid")
        decoded = _decode_cursor(cursor, _InputCursor, code="thread_history_cursor_invalid") if cursor else None
        if decoded and (decoded.thread_id != thread_id or decoded.mode != mode):
            raise ThreadError("Cursor belongs to another input directory.", code="thread_history_cursor_mismatch")
        async with self._history(
            thread_id, expected_continuation_id, decoded.continuation_id if decoded else None
        ) as history:
            position = decoded.position if decoded is not None else 0
            if position > history.turn_count:
                raise ThreadError("Input cursor is outside history.", code="thread_history_cursor_invalid")
            selected: list[T] = []
            # Cursors address raw turns. Look ahead to the next eligible input,
            # even if whole spans between pages contain only reports.
            async for raw_position, turn in read(history, position):
                if mode == "all" or (turn.schedule_origin is None and not turn.thread_message):
                    if len(selected) == limit:
                        next_cursor = _encode_cursor(
                            _InputCursor(
                                thread_id=thread_id, continuation_id=history.source_id, position=raw_position, mode=mode
                            )
                        )
                        return history.source_id, tuple(selected), next_cursor
                    selected.append(turn)
            return history.source_id, tuple(selected), None

    async def transcript_entry(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str,
        position: int,
    ) -> TranscriptEntry:
        async with self._history(thread_id, expected_continuation_id) as history:
            if position < 0 or position >= history.message_count:
                raise ThreadError("Transcript position is invalid.", code="thread_history_position_invalid")
            return (await history.entries((position,)))[0]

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

    async def _thread_with_summary(self, thread_id: str) -> tuple[Thread, ThreadSummary]:
        result = await self._store.threads.get_with_roles(thread_id)
        if result is None:
            raise ThreadError("Thread does not exist.", code="thread_missing")
        thread, owner, coordinator, worker_count = result
        thread, activity = await self._observe_execution(thread)
        deadlines = await self._retention_deadlines((thread,))
        return thread, self._summary(
            thread,
            auto_delete_at=deadlines.get(thread_id),
            configuration=await self._single_configuration(thread, owner),
            activity=activity,
            owner=owner,
            coordinator=coordinator,
            worker_count=worker_count,
        )

    async def _retention_deadlines(self, records: Sequence[Thread]) -> dict[str, datetime]:
        archived = tuple(item.thread_id for item in records if item.archived and item.archived_at is not None)
        if not archived:
            return {}
        source = await self._configurations.current()
        if source is None or source.document.thread_retention.delete_after_archive_days == "never":
            return {}
        sweep = await self._store.retention.sweep(
            source.source_digest, source.document.thread_retention, datetime.now(UTC)
        )
        busy = self._retention_busy()
        if self._active_thread_ids is not None:
            busy |= frozenset(await self._active_thread_ids())
        plans = await self._store.retention.plans(sweep, archived, busy=busy, include_owners=True)
        deadlines: dict[str, datetime] = {}
        for plan in plans:
            if plan.action == "delete" and (
                self._retention_pending_delivery is None
                or not await self._retention_pending_delivery(plan.coordinator_id or plan.root_id)
            ):
                deadlines.update((identity, plan.due_at) for identity, _ in plan.versions)
        return deadlines

    async def _observe_execution(
        self, thread: Thread, activity: RootActivityView | None = None
    ) -> tuple[Thread, RootActivityView]:
        if activity is None:
            activity = _ROOT_INACTIVE
            if thread.parent_thread_id is None and self._root_activity is not None:
                activity = await self._root_activity(thread.thread_id)
        if _unverified_execution(thread, activity):
            # Settlement saves the outcome before releasing local activity. A read
            # crossing that boundary can pair a stale running row with inactive.
            # Read the durable Thread again before reporting an unknown outcome.
            refreshed = await self._store.threads.get(thread.thread_id)
            if refreshed is not None:
                if (
                    self._root_activity is not None
                    and refreshed.parent_thread_id is None
                    and _unverified_execution(refreshed, activity)
                    and refreshed.last_execution != thread.last_execution
                ):
                    # The reread saw a newer admission. Don't compare it to an
                    # activity sample taken before the admission became visible.
                    activity = await self._root_activity(thread.thread_id)
                thread = refreshed
        return thread, activity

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

    def _summary(
        self,
        thread: Thread,
        *,
        configuration: ThreadConfigurationView,
        activity: RootActivityView,
        owner: str | None,
        coordinator: Coordinator | None,
        worker_count: int,
        auto_delete_at: datetime | None = None,
    ) -> ThreadSummary:
        goal = None if thread.read_model is None else thread.read_model.goal
        if goal is not None and goal.active and activity.state is RootActivityState.inactive:
            # An active checkpoint left by an interrupted process is not liveness.
            if goal.status == "waiting":
                if (
                    thread.archived
                    or thread.continuation is None
                    or self._is_waiting_goal is None
                    or not self._is_waiting_goal(thread.thread_id, thread.continuation.logical_digest)
                ):
                    goal = goal.model_copy(update={"status": "unverified_stop"})
            else:
                pending = thread.read_model is not None and thread.read_model.deferred_requests is not None
                goal = goal.model_copy(update={"status": "suspended" if pending else "unverified_stop"})
        execution = thread.last_execution
        if execution is not None and _unverified_execution(thread, activity):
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
            schedule_id=thread.schedule_id,
            schedule_occurrence_id=thread.schedule_occurrence_id,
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
            archived_at=thread.archived_at,
            auto_delete_at=auto_delete_at,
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
            from a13n_harness_ui.display_reader import context_header

            inspection = await context_header(self._store, thread)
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

    @asynccontextmanager
    async def _history(
        self,
        thread_id: str,
        expected_source: str | None = None,
        cursor_source: str | None = None,
        *,
        expand_tail: bool = True,
    ) -> AsyncIterator[_TranscriptView]:
        reader = self._store.display_reader
        thread = await self._required_thread(thread_id)
        source, _, child = await reader.source(thread)
        if expected_source is not None and expected_source != source:
            raise ThreadError("The selected history changed.", code="thread_history_continuation_changed")
        if cursor_source is not None and cursor_source != source:
            raise ThreadError("Cursor belongs to another history.", code="thread_history_cursor_mismatch")
        async with reader.selected(thread_id, source) as (completion_version, display):
            history = await self._transcript_view(
                source, completion_version, display, root=child is None, expand_tail=expand_tail
            )
            history.history_revision = thread.history_revision
            if child is not None and not child.detail_expired:
                history.native_child = await reader.child_transcript(child)
                entries, turns = await to_thread.run_sync(_transcript_rows, history.native_child, 0)
                history.message_count, history.turn_count = len(entries), len(turns)
                history._current = (0, entries, turns)
            yield history

    async def _transcript_view(
        self, source: str, version: int, display: PagedDisplay, *, root: bool = True, expand_tail: bool = True
    ) -> _TranscriptView:
        if root and expand_tail and not display.tail.entry_count and isinstance(display, ContinuationDisplayV3):
            display = await display.expanded_tail(self._store.objects)
        tail = display.tail
        old_tail = None
        if root and tail.chunks and not tail.entry_count:
            # Old v2 tails lacked row counts. Page links omit empty legacy rows.
            offset = display.entry_offset
            entries, turns = await to_thread.run_sync(
                _transcript_rows, await read_span(self._store.objects, tail), offset
            )
            tail = tail.model_copy(update={"entry_count": len(entries), "turn_count": len(turns)})
            old_tail = (offset, entries, turns)
        history = _TranscriptView(self._store.objects, source, version, display.model_copy(update={"tail": tail}))
        history._current = old_tail
        return history


class _TranscriptView:
    """Protocol-v1 row coordinates over one selected display directory."""

    def __init__(self, objects: ImmutableObjectStore, source_id: str, completion_version: int, display: PagedDisplay):
        self.objects = objects
        self.source_id = source_id
        self.completion_version = completion_version
        self.history_revision = 0
        self.directory = display.view(objects)
        self.message_count = display.entry_offset + display.tail.entry_count
        self.turn_count = display.turn_offset + display.tail.turn_count
        self.native_child: DisplayHistory | None = None
        self._current: tuple[int, tuple[TranscriptEntry, ...], tuple[TranscriptTurn, ...]] | None = None

    async def _span(
        self, span: DisplaySpan, offset: int
    ) -> tuple[tuple[TranscriptEntry, ...], tuple[TranscriptTurn, ...]]:
        if self._current is None or self._current[0] != offset:
            display = await read_span(self.objects, span)
            self._current = (offset, *await to_thread.run_sync(_transcript_rows, display, offset))
        return self._current[1:]

    async def entries(self, positions: tuple[int, ...]) -> tuple[TranscriptEntry, ...]:
        if not positions:
            return ()
        if self.native_child is not None and self._current is not None:
            return tuple(self._current[1][position] for position in positions)
        rows = []
        async for span in self.directory.cuts(lower=min(positions), upper=max(positions) + 1):
            offset = span.row_offset
            end = offset + span.entry_count
            selected = [position - offset for position in positions if offset <= position < end]
            if selected:
                entries, _ = await self._span(span, offset)
                rows.extend(entries[position] for position in selected)
            offset = end
            if offset > positions[-1]:
                break
        return tuple(rows)

    async def indexed_turns(self, start: int) -> AsyncIterator[tuple[int, TranscriptTurn]]:
        async for turn in self.turns(start_index=start):
            yield start, turn
            start += 1

    async def preview_turns(self, start: int) -> AsyncIterator[tuple[int, DisplayTurn | TranscriptTurn]]:
        async for position, turn, _ in self._input_turns(start, reverse=False):
            yield position, turn

    async def _input_turns(
        self, start: int, *, reverse: bool
    ) -> AsyncIterator[tuple[int, DisplayTurn | TranscriptTurn, str | None]]:
        if start < 0:
            return
        if self.native_child is not None:
            if reverse:
                assert self._current is not None
                for i in range(start, -1, -1):
                    yield i, self._current[2][i], None
            else:
                async for position, turn in self.indexed_turns(start):
                    yield position, turn, None
            return
        page: DisplayPage | None = None

        async def page_at(ordinal: int) -> DisplayPage:
            nonlocal page
            if page is None or not page.items[0].ordinal <= ordinal <= page.items[-1].ordinal:
                pointer = await anext(self.directory.pages(ordinal, ordinal))
                page = await read_page(self.objects, pointer)
            return page

        async for position, part in self.directory.preview_parts(start, reverse=reverse):
            overlays = part.turns
            if part.missing_overlays:
                span = await anext(self.directory.cuts(cut=part.cut))
                overlays = await restore_turn_overlays(self.objects, span)
            # These composer identifiers already appear on the visible input's
            # transcript parts, including in shared views. Other aliases stay private.
            sources: dict[int, str | None] = {}
            if reverse and part.input_ordinals:
                for key, ordinal in zip(part.input_keys, part.input_ordinals, strict=True):
                    if re.fullmatch(r"input[-_][0-9a-f]{32}", key):
                        sources[ordinal] = None if ordinal in sources else key
            indices = (
                range(min(len(overlays) - 1, start - position), -1, -1)
                if reverse
                else range(max(0, start - position), len(overlays))
            )
            for index in indices:
                overlay = overlays[index]
                if overlay.thread_message is None and overlay.schedule_origin is None:
                    overlay = await resolve_input_turn(overlay, page_at, objects=self.objects)
                yield position + index, overlay, sources.get(overlay.input_ordinal)

    async def turns(
        self,
        *,
        lower: int = 0,
        upper: int | None = None,
        turn_id: str | None = None,
        start_index: int = 0,
        end_index: int | None = None,
    ) -> AsyncIterator[TranscriptTurn]:
        if self.native_child is not None and self._current is not None:
            for turn in self._current[2][start_index:end_index]:
                if (
                    turn.end_position > lower
                    and (upper is None or turn.input_position < upper)
                    and (turn_id is None or turn.turn_id == turn_id)
                ):
                    yield turn
            return
        cut = None
        if turn_id is not None:
            found = await resolve_turn(self.directory, turn_id)
            if found is None:
                return
            cut, target = found
            turn_id = target.turn_id
        async for span in self.directory.cuts(lower=lower, upper=upper, cut=cut, start_index=start_index):
            offset, index = span.row_offset, span.turn_offset
            end = offset + span.entry_count
            turn_end = index + span.turn_count
            if (
                span.turn_count
                and end > lower
                and (upper is None or offset < upper)
                and turn_end > start_index
                and (end_index is None or index < end_index)
                and (turn_id is None or any(turn.turn_id == turn_id for turn in span.turns))
            ):
                _, turns = await self._span(span, offset)
                for i, turn in enumerate(turns, index):
                    if (
                        i >= start_index
                        and (end_index is None or i < end_index)
                        and turn.end_position > lower
                        and (upper is None or turn.input_position < upper)
                        and (turn_id is None or turn.turn_id == turn_id)
                    ):
                        yield turn

    async def linked(
        self, kind: Literal["app", "tool"], key: str, *, reverse: bool = False
    ) -> AsyncIterator[tuple[DisplayPage, Item]]:
        async for page in self._pages(reverse=reverse):
            for link in reversed(page.links) if reverse else page.links:
                if link.kind == kind and link.key == key:
                    yield page, page.items[link.ordinal - page.items[0].ordinal]

    async def tool_apps(self, item: Item, page: DisplayPage) -> tuple[AppReference, ...]:
        if edge := next((edge for edge in page.fields.get(item.id, ()) if edge.field == "mcp_apps"), None):
            apps = await read_value(self.objects, edge)
        else:
            apps = item.content.get("mcp_apps")
        return tuple(AppReference.model_validate(app, strict=False) for app in apps) if isinstance(apps, list) else ()

    async def _pages(self, *, reverse: bool = False) -> AsyncIterator[DisplayPage]:
        async for pointer in self.directory.pages(reverse=reverse):
            yield await read_page(self.objects, pointer)

    async def prediction_entries(self, *, reverse: bool = False) -> AsyncGenerator[tuple[TranscriptEntry, bool]]:
        # Bound hydration on long worker-heavy Threads, including when fewer than three human inputs exist.
        positions: list[int] = []
        async for position in self.title_positions(
            limit=_PREDICTION_RECENT_CANDIDATES if reverse else None, reverse=reverse
        ):
            positions.append(position)
            if len(positions) == 24:
                for entry in await self._prediction_batch(positions, reverse):
                    yield entry
                positions.clear()
        if positions:
            for entry in await self._prediction_batch(positions, reverse):
                yield entry

    async def _prediction_batch(self, positions: list[int], reverse: bool) -> list[tuple[TranscriptEntry, bool]]:
        result = []
        async for span in self.directory.cuts(lower=min(positions), upper=max(positions) + 1):
            offset = span.row_offset
            end = offset + span.entry_count
            selected = sorted(position - offset for position in positions if offset <= position < end)
            if selected:
                entries, turns = await self._span(span, offset)
                scheduled = {turn.input_position for turn in turns if turn.schedule_origin is not None}
                result.extend((entries[position], position + offset in scheduled) for position in selected)
            offset = end
            if offset > max(positions):
                break
        if reverse:
            result.reverse()
        return result

    async def title_positions(self, *, limit: int | None = None, reverse: bool = False) -> AsyncIterator[int]:
        previous = None
        count = 0
        async for page in self._pages(reverse=reverse):
            positions = sorted(
                {
                    int(link.key)
                    for link in page.links
                    if link.kind == "title" and _title_item(page.items[link.ordinal - page.items[0].ordinal])
                },
                reverse=reverse,
            )
            for position in positions:
                if position == previous:
                    continue
                yield position
                previous = position
                count += 1
                if count == limit:
                    return


def _title_item(item: Item) -> bool:
    content = item.content
    meta = content.get("metadata")
    metadata = meta if isinstance(meta, dict) else {}
    ui = metadata.get("harness_ui")
    ui = ui if isinstance(ui, dict) else {}
    if (
        metadata.get("a13n.context") in ("handoff", "compaction")
        or ui.get("mcp_app_context")
        or ui.get("long_text_skipped")
    ):
        return False
    text = content.get("text")
    has_text = bool(isinstance(text, str) and text.strip()) or "text" in item.content_refs
    if content.get("role") == "assistant":
        return has_text
    if metadata.get("a13n.steering-source", "user") != "user":
        return False
    attachment = ui.get("attachment")
    return (
        has_text
        or content.get("input_media") is not None
        or bool(ui.get("selected_skills"))
        or (isinstance(attachment, dict) and attachment.get("attachment_id") is not None)
    )


def _transcript_rows(
    display: DisplayHistory, offset: int
) -> tuple[tuple[TranscriptEntry, ...], tuple[TranscriptTurn, ...]]:
    from a13n_harness_ui.display_projection import display_entries, display_turns

    entries = tuple(
        entry.model_copy(update={"position": entry.position + offset}) for entry in display_entries(display)
    )
    turns = tuple(
        turn.model_copy(
            update={
                "content_revision": hashlib.sha256(
                    (
                        "["
                        + ",".join(
                            entry.model_dump_json() for entry in entries[turn.input_position : turn.end_position]
                        )
                        + "]"
                    ).encode()
                ).hexdigest(),
                "input_position": turn.input_position + offset,
                "end_position": turn.end_position + offset,
                "final_position": None if turn.final_position is None else turn.final_position + offset,
                "output_position": None if turn.output_position is None else turn.output_position + offset,
                "app_positions": tuple(position + offset for position in turn.app_positions),
            }
        )
        for turn in display_turns(display)
    )
    return entries, turns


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
        private_network_access=value.private_network_access,
        model_controls=value.model_controls,
        working_directory_mode=value.working_directory_mode,
        local_roots=value.local_roots,
        environment_profile_id=value.environment_profile_id,
        environment_bindings=value.environment_bindings,
        default_environment=value.default_environment,
        browser_bindings=value.browser_bindings,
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
    arguments, arguments_omitted = bounded_json(request.args)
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
    projected, omitted = bounded_json(value)
    if omitted or not isinstance(projected, dict):
        return None, True
    return projected, False


__all__ = ["ActiveThreadIdsLookup", "RootActivityBatchLookup", "RootActivityLookup", "ThreadProjectionService"]
