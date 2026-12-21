"""Detached bounded projections used by interactive Harness UI surfaces."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Literal

from a13n_harness import DeferredToolRequests
from a13n_harness.capabilities import AskUserQuestionRequest, BoundSkillCatalog
from a13n_harness.tools.client import client_tool_name
from anyio import to_thread
from pydantic import JsonValue, TypeAdapter, ValidationError

from a13n_harness_ui.composition import (
    AgentCompositionResolver,
    CompositionAcceptanceService,
    ResolvedRunComposition,
    ThreadCompositionSelection,
)
from a13n_harness_ui.configuration import LoadedHarnessUiConfiguration
from a13n_harness_ui.configuration.models import CodexSubscriptionAuthentication, ModelResource
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch, default_local_root, local_root_aliases
from a13n_harness_ui.environment_profiles import built_in_environment_profile
from a13n_harness_ui.environment_runtime import EnvironmentRunService
from a13n_harness_ui.errors import AppStateError, ThreadError
from a13n_harness_ui.extensions.catalog import create_skill_manager
from a13n_harness_ui.media_understanding import environment_media_kinds
from a13n_harness_ui.model_controls import describe_model_controls
from a13n_harness_ui.root_run import RootRunCoordinator
from a13n_harness_ui.storage import LocalStore
from a13n_harness_ui.storage.contracts import DIRECTORY_FIELDS, Thread, ThreadConfigurationMutation
from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator
from a13n_harness_ui.surfaces import (
    ActivitySummary,
    AgentSummary,
    ApprovalRequestView,
    ChildStatusCounts,
    DecisionBatchView,
    EnvironmentProfileSummary,
    ExternalRequestView,
    LaunchProjectAmbiguous,
    LaunchProjectResolution,
    LaunchProjectSelected,
    LaunchProjectUnmatched,
    ModelSubscriptionSummary,
    ModelSummary,
    NewThreadDefaults,
    NotePage,
    PendingDecisionSummary,
    ProjectPathCompletion,
    ProjectPathCompletionPage,
    ProjectSummary,
    QuestionOptionView,
    QuestionView,
    ReviewView,
    RootActivityState,
    RootOperationSummary,
    SelectableResourceSummary,
    SkillCatalogItemView,
    SkillCatalogView,
    SkillReference,
    StructuredQuestionRequestView,
    TaskPage,
    ThreadActivityPage,
    ThreadActivityView,
    ThreadSelectorCatalog,
    ThreadSummary,
)
from a13n_harness_ui.thread_links import ThreadLinks
from a13n_harness_ui.thread_projection import ThreadProjectionService
from a13n_harness_ui.thread_service import (
    RootThreadDefaults,
    ThreadService,
)

_MAX_PATH_SCAN = 10_000
_JSON_ADAPTER = TypeAdapter(JsonValue)


def _model_subscription_summary(item: ModelResource) -> ModelSubscriptionSummary | None:
    if isinstance(item.authentication, CodexSubscriptionAuthentication):
        return ModelSubscriptionSummary(
            provider="codex",
            group_id=item.authentication.group or "codex-default",
        )
    return None


class TerminalProjectionService:
    """Build cohesive terminal views without exposing App internals."""

    def __init__(
        self,
        *,
        store: LocalStore,
        configurations: CompositionAcceptanceService,
        thread_service: ThreadService,
        threads: ThreadProjectionService,
        thread_links: ThreadLinks,
        root_runs: RootRunCoordinator,
        children: HarnessUiSubagentOperator,
        configuration_path: Path | None,
        environments: EnvironmentRunService,
        resolver: AgentCompositionResolver,
    ) -> None:
        self._store = store
        self._configurations = configurations
        self._thread_service = thread_service
        self._threads = threads
        self._thread_links = thread_links
        self._root_runs = root_runs
        self._children = children
        self._configuration_path = configuration_path
        self._environments = environments
        self._resolver = resolver

    async def resolve_launch_project(
        self,
        directory: Path,
        *,
        project_id: str | None = None,
    ) -> LaunchProjectResolution:
        source = await self._required_configuration()
        normalized = await to_thread.run_sync(_normalize_directory, directory)
        projects = await self._threads.projects()
        by_id = {item.project_id: item for item in projects}
        configuration_path = None if self._configuration_path is None else os.fspath(self._configuration_path)
        if project_id is not None:
            selected = by_id.get(project_id)
            if selected is None:
                raise ThreadError("The selected launch Project is unavailable.", code="project_missing")
            return LaunchProjectSelected(
                directory=os.fspath(normalized),
                project=selected,
                configuration_path=configuration_path,
            )

        matches: list[tuple[int, ProjectSummary]] = []
        for project in source.projects.values():
            if not project.roots:
                continue
            first_root = Path(project.roots[0].path)
            if _is_relative_to(normalized, first_root):
                matches.append((len(first_root.parts), by_id[project.id]))
        if not matches:
            return LaunchProjectUnmatched(
                directory=os.fspath(normalized),
                configuration_path=configuration_path,
            )
        specificity = max(item[0] for item in matches)
        selected = tuple(
            sorted(
                (project for length, project in matches if length == specificity),
                key=lambda item: (item.position, item.project_id),
            )
        )
        if len(selected) == 1:
            return LaunchProjectSelected(
                directory=os.fspath(normalized),
                project=selected[0],
                configuration_path=configuration_path,
            )
        return LaunchProjectAmbiguous(
            directory=os.fspath(normalized),
            projects=selected,
            configuration_path=configuration_path,
        )

    async def thread_activity(
        self,
        *,
        project_id: str | None,
        project_scope: Literal["all", "projectless", "unavailable"] = "all",
        query: str | None = None,
        include_archived: bool = False,
        archived_only: bool = False,
        include_active: bool = False,
        include_starred: bool = False,
        include_pending: bool = False,
        pinned: bool | None = None,
        coordinator_thread_id: str | None = None,
        independent_only: bool = False,
        cursor: str | None = None,
        limit: int = 20,
    ) -> ThreadActivityPage:
        source = await self._required_configuration()
        if project_id is not None and project_scope != "all":
            raise ThreadError("Choose a Project or a Project scope.", code="thread_page_invalid")
        unavailable = None
        if project_scope == "unavailable":
            recency = await self._store.threads.project_recency(include_archived=include_archived or archived_only)
            unavailable = tuple(sorted(set(recency) - source.projects.keys()))
        active_ids = await self._root_runs.active_thread_ids() if include_active or include_pending else ()
        waiting_ids: tuple[str, ...] = ()
        waiting_roots: set[str] | None = None
        if include_pending and pinned is not True:
            waiting_roots = set(await self._store.threads.waiting_root_ids())
            waiting_owners = await self._store.threads.unarchived_worker_owners(waiting_roots.difference(active_ids))
            waiting_ids = tuple(waiting_roots | waiting_owners)
        active_owners = (
            await self._store.threads.unarchived_worker_owners(active_ids)
            if pinned is not True and (include_pending or independent_only)
            else set()
        )
        partition_active_ids = (*active_ids, *active_owners.difference(waiting_ids))
        # Project/Recent navigation keeps an archived owner as an anchor for
        # active workers without adding it to history or the unarchived total.
        archived_anchors = (
            independent_only and include_active and not include_pending and pinned is False and bool(active_owners)
        )
        list_records = partial(
            self._threads.list_thread_records,
            query=query,
            project_id=project_id,
            projectless=project_scope == "projectless",
            project_ids=unavailable,
            coordinator_thread_id=coordinator_thread_id,
            independent_only=independent_only,
            exclude_bot=independent_only or pinned is True,
            include_archived=include_archived,
            archived_only=archived_only,
            pinned=pinned,
            sort="pinned" if pinned is True else "touched",
            active_thread_ids=partition_active_ids,
            waiting_ids=waiting_ids,
            cache_activity=True,
        )

        async def partition(
            *, active: bool | None, starred: bool | None = None, pending: bool | None = None
        ) -> list[Thread]:
            threads: list[Thread] = []
            partition_cursor = None
            while True:
                page = await list_records(
                    active_only=active,
                    include_archived=include_archived or (active is True and archived_anchors),
                    pending_only=pending,
                    starred=starred,
                    cursor=partition_cursor,
                    limit=100,
                    count="none",
                )
                threads.extend(
                    thread
                    for thread in page.threads
                    if include_archived or archived_only or not thread.archived or thread.thread_id in active_owners
                )
                partition_cursor = page.next_cursor
                if partition_cursor is None:
                    return threads

        pending_threads: list[Thread] = []
        if pinned is True:
            global_pinned_nav = (
                cursor is None
                and include_active
                and bool(active_ids)
                and not query
                and project_id is None
                and project_scope == "all"
                and coordinator_thread_id is None
                and not independent_only
                and not include_archived
                and not archived_only
            )
            active_threads = (
                list(await self._store.threads.active_workers_for_pinned(active_ids)) if global_pinned_nav else []
            )
            starred_threads: list[Thread] = []
            page = await list_records(
                cursor=cursor,
                limit=limit,
                count="filtered",
            )
        else:
            inactive = False if include_active or include_pending else None
            not_pending = False if include_pending else None
            active_threads = await partition(active=True) if cursor is None and partition_active_ids else []
            pending_threads = (
                await partition(active=inactive, pending=True) if cursor is None and include_pending else []
            )
            starred_threads = (
                await partition(active=inactive, starred=True, pending=not_pending)
                if cursor is None and include_starred
                else []
            )
            page = await list_records(
                starred=False if include_starred else None,
                active_only=inactive,
                pending_only=not_pending,
                cursor=cursor,
                limit=limit,
                count="unpartitioned",
            )
        rows = await self._activity_rows(
            (*active_threads, *pending_threads, *starred_threads, *page.threads), source, waiting_roots=waiting_roots
        )
        pending_offset = len(active_threads)
        starred_offset = pending_offset + len(pending_threads)
        recent_offset = starred_offset + len(starred_threads)
        return ThreadActivityPage(
            project_id=project_id,
            active_rows=rows[:pending_offset],
            pending_rows=rows[pending_offset:starred_offset],
            starred_rows=rows[starred_offset:recent_offset],
            rows=rows[recent_offset:],
            total=page.total,
            next_cursor=page.next_cursor,
        )

    async def lookup_thread_activity(self, thread_ids: tuple[str, ...]) -> tuple[ThreadActivityView, ...]:
        source = await self._required_configuration()
        records = await self._threads.lookup_thread_records(thread_ids, include_hidden=False, cache_activity=True)
        return await self._activity_rows(records, source)

    async def _activity_rows(
        self,
        records: tuple[Thread, ...],
        source: LoadedHarnessUiConfiguration,
        *,
        waiting_roots: set[str] | None = None,
    ) -> tuple[ThreadActivityView, ...]:
        if not records:
            return ()
        thread_ids = tuple(item.thread_id for item in records)
        threads = await self._threads.summarize_records(records, generation=source)
        latest = await self._root_runs.latest_summaries(thread_ids)
        counts, running = await self._store.child_executions.status_counts_for_roots(thread_ids)
        active_child_ids = await self._children.active_execution_ids()
        active_worker_counts: dict[str, int] = {}
        waiting_worker_owners: set[str] = set()
        coordinators = [
            thread.thread_id for thread in threads if thread.role == "coordinator" and thread.unarchived_worker_count
        ]
        if coordinators:
            active_ids = set(await self._root_runs.active_thread_ids())
            active_worker_counts = await self._store.threads.unarchived_worker_counts(active_ids)
            if waiting_roots is None:
                waiting_roots = set(await self._store.threads.waiting_root_ids(coordinators=coordinators))
            waiting_ids = waiting_roots.difference(active_ids)
            waiting_worker_owners = await self._store.threads.unarchived_worker_owners(waiting_ids)

        url_links = await self._thread_links.read_activity_urls(thread_ids)
        rows: list[ThreadActivityView] = []
        for thread, record in zip(threads, records, strict=True):
            read_model = record.read_model
            activity = read_model.latest_activity if read_model is not None else None
            retained_activity = (
                ActivitySummary(kind=activity.kind, text=activity.text, occurred_at=activity.occurred_at)
                if activity is not None
                else None
            )
            project = (
                source.projects.get(thread.configuration.project_id)
                if thread.configuration.project_id is not None
                else None
            )
            agent = source.agents.get(thread.configuration.agent_source.id)
            profile = built_in_environment_profile(thread.configuration.environment_profile_id)
            custom_profile = source.environment_profiles.get(thread.configuration.environment_profile_id)
            environment_name = (
                profile.name
                if profile is not None
                else custom_profile.name
                if custom_profile is not None
                else thread.configuration.environment_profile_id
            )
            configuration = thread.configuration
            branch_snapshot = record.git_branch_snapshot
            if (
                branch_snapshot is not None
                and branch_snapshot.primary_root is not None
                and (
                    not configuration.working_directories_available
                    or branch_snapshot.primary_root
                    != default_local_root(
                        configuration.local_roots,
                        configuration.default_environment,
                        reserved=(binding.alias for binding in configuration.environment_bindings),
                    )
                )
            ):
                branch_snapshot = None
            bindings = configuration.environment_bindings
            default_alias = configuration.default_environment
            if default_alias is None and not configuration.local_roots and bindings:
                default_alias = bindings[0].alias
            default_binding = next((binding for binding in bindings if binding.alias == default_alias), None)
            device = source.devices.get(default_binding.device_id) if default_binding is not None else None
            additional_device_ids = {binding.device_id for binding in bindings}
            if default_binding is not None:
                additional_device_ids.discard(default_binding.device_id)
            status_counts = counts.get(thread.thread_id, {})
            running_ids = running.get(thread.thread_id, ())
            active = sum(1 for execution_id in running_ids if execution_id in active_child_ids)
            child_counts = ChildStatusCounts(
                running=status_counts.get("running", 0),
                succeeded=status_counts.get("succeeded", 0),
                failed=status_counts.get("failed", 0),
                cancelled=status_counts.get("cancelled", 0),
                lost=status_counts.get("lost", 0),
                active=active,
                unavailable=len(running_ids) - active,
            )
            operation = latest.get(thread.thread_id)
            decision = _pending_summary(read_model.deferred_requests) if read_model is not None else None
            actions: list[Literal["open", "archive", "respond", "wait", "steer", "cancel"]] = ["open"]
            if thread.root_activity.state is RootActivityState.inactive:
                if decision is not None:
                    actions.append("respond")
                if not thread.archived and thread.thread_id not in active_worker_counts:
                    actions.append("archive")
            else:
                actions.extend(thread.root_activity.available_actions)
            rows.append(
                ThreadActivityView(
                    thread=thread,
                    project_name=project.name
                    if project is not None
                    else thread.configuration.project_id or "No project",
                    agent_name=agent.name if agent is not None else thread.configuration.agent_source.id,
                    environment_name=environment_name,
                    git_branch=branch_snapshot.branch if branch_snapshot is not None else None,
                    git_detached=branch_snapshot is not None and branch_snapshot.branch is None,
                    url_links=url_links.get(thread.thread_id, ()),
                    default_device_name=device.name if device is not None else None,
                    default_device_remote=default_binding is not None,
                    additional_device_count=len(additional_device_ids),
                    active_worker_count=active_worker_counts.get(thread.thread_id, 0),
                    waiting_worker=thread.thread_id in waiting_worker_owners,
                    pending_decision=decision,
                    latest_operation=operation,
                    children=child_counts,
                    latest_activity=_latest_activity(
                        thread,
                        decision,
                        operation,
                        child_counts,
                        retained_activity,
                    ),
                    available_actions=tuple(dict.fromkeys(actions)),
                )
            )
        return tuple(rows)

    async def note_page(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
    ) -> NotePage:
        """Full note values, bounded by count and UTF-8 bytes, from the selected checkpoint."""
        thread = await self._store.threads.get(thread_id)
        if thread is None:
            raise ThreadError("Thread does not exist.", code="thread_missing")
        continuation_id = thread.continuation.logical_digest if thread.continuation is not None else None
        if expected_continuation_id is not None and continuation_id != expected_continuation_id:
            raise ThreadError("The selected continuation changed.", code="thread_continuation_conflict")
        if thread.continuation is None:
            return NotePage()
        data = await self._store.work.read(thread_id, thread.continuation, ("notes",))
        if data is None:
            raise ThreadError("Saved work is not available yet.", code="thread_work_unavailable")
        page = (
            await to_thread.run_sync(NotePage.model_validate_json, data.notes_json) if data.notes_json else NotePage()
        )
        return page.model_copy(update={"continuation_id": continuation_id})

    async def task_page(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        limit: int = 100,
    ) -> TaskPage:
        if not 1 <= limit <= 256:
            raise ThreadError("Task page is outside supported bounds.", code="task_page_invalid")
        thread = await self._store.threads.get(thread_id)
        if thread is None:
            raise ThreadError("Thread does not exist.", code="thread_missing")
        continuation_id = thread.continuation.logical_digest if thread.continuation is not None else None
        if expected_continuation_id is not None and continuation_id != expected_continuation_id:
            raise ThreadError("The selected continuation changed.", code="thread_continuation_conflict")
        if thread.continuation is None:
            return TaskPage(continuation_id=None)
        data = await self._store.work.read(thread_id, thread.continuation, ("tasks",))
        if data is None:
            raise ThreadError("Saved work is not available yet.", code="thread_work_unavailable")
        page = (
            await to_thread.run_sync(TaskPage.model_validate_json, data.tasks_json) if data.tasks_json else TaskPage()
        )
        page = page.model_copy(update={"continuation_id": continuation_id})
        return page.model_copy(update={"tasks": page.tasks[:limit], "omitted": max(0, page.total - limit)})

    async def decisions(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
    ) -> DecisionBatchView | None:
        thread = await self._store.threads.get(thread_id)
        if thread is None:
            raise ThreadError("Thread does not exist.", code="thread_missing")
        continuation_id = thread.continuation.logical_digest if thread.continuation is not None else None
        if expected_continuation_id is not None and continuation_id != expected_continuation_id:
            raise ThreadError("The selected continuation changed.", code="thread_continuation_conflict")
        if thread.continuation is None or continuation_id is None:
            return None
        if thread.read_model is None:
            raise ThreadError("Decision query data is not available yet.", code="thread_read_model_unavailable")
        requests = thread.read_model.deferred_requests
        if requests is None or (not requests.calls and not requests.approvals):
            return None
        projected = []
        for request in (entry.target_call for entry in requests.calls):
            raw_metadata = requests.metadata.get(request.tool_call_id)
            metadata = _json_mapping(raw_metadata)
            metadata_omitted = raw_metadata is not None and metadata is None
            name = client_tool_name(request, raw_metadata or {})
            if name == "ask_user_question":
                try:
                    questions = AskUserQuestionRequest.model_validate(request.args_as_dict())
                except ValidationError as exc:
                    raise ThreadError(
                        "A structured user question is invalid.",
                        code="thread_deferred_request_invalid",
                    ) from exc
                projected.append(
                    StructuredQuestionRequestView(
                        request_id=request.tool_call_id,
                        tool_name=name,
                        questions=tuple(
                            QuestionView(
                                question=item.question,
                                header=item.header,
                                options=tuple(
                                    QuestionOptionView(label=option.label, description=option.description)
                                    for option in item.options
                                ),
                                multi_select=item.multi_select,
                            )
                            for item in questions.questions
                        ),
                        metadata=metadata,
                        metadata_omitted=metadata_omitted,
                    )
                )
            else:
                value, omitted = _bounded_json(request.args)
                projected.append(
                    ExternalRequestView(
                        request_id=request.tool_call_id,
                        tool_name=name,
                        arguments=value,
                        arguments_omitted=omitted,
                        metadata=metadata,
                        metadata_omitted=metadata_omitted,
                    )
                )
        for request in (entry.target_call for entry in requests.approvals):
            value, omitted = _bounded_json(request.args)
            raw_metadata = requests.metadata.get(request.tool_call_id)
            metadata = _json_mapping(raw_metadata)
            projected.append(
                ApprovalRequestView(
                    request_id=request.tool_call_id,
                    tool_name=request.tool_name,
                    arguments=value,
                    arguments_omitted=omitted,
                    metadata=metadata,
                    metadata_omitted=raw_metadata is not None and metadata is None,
                    override_allowed=not omitted,
                )
            )
        deadline = self._root_runs.interaction_deadline(thread_id, continuation_id)
        return DecisionBatchView(
            continuation_id=continuation_id,
            requests=tuple(projected),
            expires_at=deadline.expires_at if deadline is not None else None,
            server_time=deadline.server_time if deadline is not None else None,
            can_extend=deadline is not None and deadline.can_extend,
        )

    async def selectors(self, environments: tuple[EnvironmentProfileSummary, ...]) -> ThreadSelectorCatalog:
        source = await self._required_configuration()
        paths = {
            item.resource_id: item.relative_path
            for item in await self._store.configurations.resources(source.source_digest)
        }
        return ThreadSelectorCatalog(
            dictation=source.document.dictation
            if source.document.dictation.backend == "codex" or source.document.dictation.model
            else None,
            media_understanding=source.document.media_understanding.selections(),
            media_understanding_environment=environment_media_kinds(),
            agents=tuple(
                sorted(
                    (
                        *(
                            AgentSummary(
                                tool_search_mcp_servers=tuple(
                                    server for group in item.tool_search.groups.values() for server in group.mcp_servers
                                )
                                if item.tool_search is not None and item.tool_search.enabled
                                else (),
                                agent_id=item.id,
                                name=item.name,
                                description=item.description,
                                model_id=item.model,
                                source_path=paths.get(item.id, "a13n-harness-ui.yaml"),
                            )
                            for item in source.agents.values()
                        ),
                        *(
                            AgentSummary(
                                kind="acp_agent",
                                agent_id=item.id,
                                name=item.name,
                                description=item.description,
                                preset=item.preset,
                                default_options=item.profile_default_options(),
                                source_path=paths[item.id],
                            )
                            for item in source.acp_agents.values()
                        ),
                    ),
                    key=lambda item: (item.name.casefold(), item.agent_id),
                )
            ),
            models=tuple(
                ModelSummary(
                    model_id=item.id,
                    name=item.name,
                    description=item.description,
                    route=item.route,
                    **describe_model_controls(item.route, item.settings).model_dump(),
                    media_capabilities=item.media_capabilities(),
                    subscription=_model_subscription_summary(item),
                )
                for item in sorted(source.models.values(), key=lambda item: (item.name.casefold(), item.id))
            ),
            environments=environments,
            harness_plugins=tuple(
                SelectableResourceSummary(
                    resource_id=item.id,
                    name=item.name,
                    kind="harness_plugin",
                    implementation_key=item.plugin_key,
                    source_path=paths.get(item.id, "a13n-harness-ui.yaml"),
                )
                for item in sorted(source.harness_plugins.values(), key=lambda item: (item.name.casefold(), item.id))
            ),
            environment_run_extensions=tuple(
                SelectableResourceSummary(
                    resource_id=item.id,
                    name=item.name,
                    kind="environment_run_extension",
                    implementation_key=item.extension_key,
                    source_path=paths.get(item.id, "a13n-harness-ui.yaml"),
                )
                for item in sorted(
                    source.environment_run_extensions.values(),
                    key=lambda item: (item.name.casefold(), item.id),
                )
            ),
            mcp_servers=tuple(
                SelectableResourceSummary(
                    resource_id=item.id,
                    name=item.name,
                    kind="mcp_server",
                    selected_tool_count=len(item.tools) if item.tools is not None else None,
                    source_path=paths.get(item.id, "a13n-harness-ui.yaml"),
                )
                for item in sorted(source.mcp_servers.values(), key=lambda item: (item.name.casefold(), item.id))
            ),
        )

    async def complete_project_paths(
        self,
        *,
        project_id: str,
        query: str = "",
        limit: int = 50,
    ) -> ProjectPathCompletionPage:
        if len(query) > 512 or not 1 <= limit <= 100:
            raise ThreadError("Project path completion request is invalid.", code="project_path_query_invalid")
        source = await self._required_configuration()
        project = source.projects.get(project_id)
        if project is None:
            raise ThreadError("The selected Project is unavailable.", code="project_missing")
        items, truncated = await to_thread.run_sync(
            _scan_project_paths,
            project_id,
            tuple(item.path for item in project.roots),
            query,
            limit,
            tuple(binding.alias for binding in project.defaults.environment_bindings or ()),
        )
        return ProjectPathCompletionPage(
            project_id=project_id,
            query=query,
            items=items,
            truncated=truncated,
        )

    async def skill_catalog(
        self,
        *,
        thread_id: str | None = None,
        defaults: NewThreadDefaults | None = None,
        environment: EnvironmentSelectionPatch | None = None,
        mutation: ThreadConfigurationMutation | None = None,
        coordinator: bool = False,
        coordinator_thread_id: str | None = None,
    ) -> SkillCatalogView:
        receipt_id: str | None = None
        context_kind: Literal["draft", "idle", "active"] = "draft"
        thread = None
        if thread_id is not None:
            operation = await self._root_runs.active(thread_id)
            if operation is None:
                context_kind = "idle"
            else:
                context_kind = "active"
                receipt_id = operation.receipt.receipt_id
                frozen = self._root_runs.skill_catalog(receipt_id)
                if frozen is None:
                    raise ThreadError("The Run's Skill catalog is still preparing.", code="skill_catalog_preparing")
                return _skill_catalog_view(frozen, context_kind="active", thread_id=thread_id, receipt_id=receipt_id)
            thread = await self._store.threads.get(thread_id)
            if thread is None:
                raise ThreadError("Thread does not exist.", code="thread_missing")
        # Active catalogs belong to the admitted Run. Current configuration may
        # have changed (or become unreadable) without changing that live Run.
        source = await self._required_configuration()
        if thread is None:
            selected = defaults or NewThreadDefaults()
            resolved = (
                await self._thread_service.resolve_creation(
                    source, RootThreadDefaults.from_surface(selected), coordinator_thread_id
                )
            ).configuration
            owner = coordinator_thread_id
            role: Literal["ordinary", "coordinator", "worker"] = (
                "worker"
                if owner is not None
                else "coordinator"
                if coordinator and resolved.project_id is not None
                else "ordinary"
            )
        else:
            resolved = (
                await self._thread_service.preview_mutation(source, thread, mutation)
                if mutation is not None
                else await self._thread_service.effective_configuration(thread, generation=source)
            )
            owner = (await self._store.threads.worker_owners((thread.thread_id,))).get(thread.thread_id)
            is_coordinator = owner is None and await self._store.threads.is_coordinator(thread.thread_id)
            role = (
                "worker"
                if owner is not None
                else "coordinator"
                if is_coordinator or (coordinator and resolved.project_id is not None)
                else "ordinary"
            )
        selection = replace(
            ThreadCompositionSelection.from_configuration(thread_id or "skill-preview", resolved),
            role=role,
            coordinator_thread_id=owner,
        )
        captured = None
        if (
            thread is not None
            and thread.continuation is not None
            and (thread.read_model is None or thread.read_model.deferred_requests is not None)
        ):
            continuation = await self._store.read_continuation_metadata(thread.thread_id, thread.continuation)
            if continuation.deferred_requests is not None:
                captured = await self._store.objects.read_model(continuation.run_composition, ResolvedRunComposition)
        patched = frozenset() if mutation is None else frozenset(mutation.patch.model_fields_set)
        if patched & DIRECTORY_FIELDS or "working_directory_mode" in patched:
            patched |= DIRECTORY_FIELDS
        selection = selection.with_environment(
            environment,
            captured=captured,
            patched=patched,
        )
        composition = self._resolver.resolve_run(source, selection)
        recipe = next((item for item in composition.root.capabilities if item.capability == "skills"), None)
        catalog = BoundSkillCatalog(items=())
        if recipe is not None:
            async with self._environments.preview(composition) as (bound, path_layout):
                manager = create_skill_manager(
                    recipe.configuration,
                    path_layout=path_layout,
                    include_coordinator_skills=composition.role == "coordinator",
                )
                catalog = await manager.scan_environment(environment=bound)
        return _skill_catalog_view(catalog, context_kind=context_kind, thread_id=thread_id, receipt_id=receipt_id)

    async def validate_skill_references(
        self,
        references: tuple[SkillReference, ...],
        *,
        thread_id: str | None = None,
        defaults: NewThreadDefaults | None = None,
    ) -> tuple[str, ...]:
        if not references:
            return ()
        catalog = await self.skill_catalog(thread_id=thread_id, defaults=defaults)
        return self.validate_references_against(catalog, references)

    def validate_references_against(
        self,
        catalog: SkillCatalogView,
        references: tuple[SkillReference, ...],
    ) -> tuple[str, ...]:
        if not references:
            return ()
        names = tuple(item.name for item in references)
        if len(names) != len(set(names)):
            raise ThreadError("Skill references must be unique.", code="skill_reference_invalid")
        for reference in references:
            matches = tuple(item for item in catalog.items if item.name == reference.name)
            if len(matches) != 1:
                raise ThreadError("A selected Skill is unavailable.", code="skill_reference_unavailable")
            # Completion references are previews, not version locks. Resolve an old
            # catalog's name against the fresh (or active Run's pinned) catalog.
            if reference.catalog_id == catalog.catalog_id and reference.item_id != matches[0].item_id:
                raise ThreadError("A selected Skill is unavailable.", code="skill_reference_unavailable")
        return names

    async def retained_review(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str,
        position: int,
        tool_call_id: str,
    ) -> ReviewView:
        try:
            entry = await self._threads.transcript_entry(
                thread_id=thread_id,
                expected_continuation_id=expected_continuation_id,
                position=position,
            )
        except ThreadError as exc:
            if exc.code != "thread_history_position_invalid":
                raise
            return ReviewView(
                lifecycle="unavailable",
                kind="generic",
                title="Tool detail",
                unavailable_reason="The selected transcript entry is unavailable.",
            )
        part = next((item for item in entry.parts if item.tool_call_id == tool_call_id), None)
        if part is None:
            return ReviewView(
                lifecycle="unavailable",
                kind="generic",
                title="Tool detail",
                unavailable_reason="The selected tool call is unavailable.",
            )
        kind: Literal["json", "shell", "task", "child", "diff", "generic"] = "json"
        tool_name = part.tool_name or "Tool"
        lowered = tool_name.casefold()
        if "shell" in lowered:
            kind = "shell"
        elif "task" in lowered:
            kind = "task"
        elif "subagent" in lowered or "child" in lowered:
            kind = "child"
        elif any(token in lowered for token in ("edit", "write", "patch", "diff")):
            kind = "diff"
        return ReviewView(
            lifecycle="closed",
            kind=kind,
            title=tool_name,
            summary=part.text,
            value=part.value,
            truncated=part.text_truncated,
            omitted=part.value_omitted,
        )

    async def deferred_review(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str,
        request_id: str,
    ) -> ReviewView:
        decisions = await self.decisions(
            thread_id=thread_id,
            expected_continuation_id=expected_continuation_id,
        )
        request = (
            None
            if decisions is None
            else next(
                (item for item in decisions.requests if item.request_id == request_id),
                None,
            )
        )
        if request is None:
            return ReviewView(
                lifecycle="unavailable",
                kind="generic",
                title="Decision detail",
                unavailable_reason="The selected pending request is unavailable.",
            )
        arguments_omitted = (
            request.arguments_omitted if isinstance(request, ApprovalRequestView | ExternalRequestView) else False
        )
        return ReviewView(
            lifecycle="pending",
            kind="json",
            title=request.tool_name,
            value=request.model_dump(mode="json"),
            omitted=arguments_omitted,
        )

    async def task_review(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str,
        task_id: str,
    ) -> ReviewView:
        page = await self.task_page(
            thread_id=thread_id,
            expected_continuation_id=expected_continuation_id,
            limit=256,
        )
        task = next((item for item in page.tasks if item.task_id == task_id), None)
        if task is None:
            return ReviewView(
                lifecycle="unavailable",
                kind="task",
                title=task_id,
                unavailable_reason="The selected task is unavailable or omitted.",
                omitted=page.omitted > 0,
            )
        return ReviewView(
            lifecycle="closed",
            kind="task",
            title=task.subject,
            summary=task.active_form,
            value=task.model_dump(mode="json"),
        )

    async def child_review(
        self,
        *,
        parent_thread_id: str,
        execution_id: str,
    ) -> ReviewView:
        page = await self._children.query_child_executions(
            parent_thread_id=parent_thread_id,
            execution_id=execution_id,
            limit=1,
        )
        if not page.executions:
            return ReviewView(
                lifecycle="unavailable",
                kind="child",
                title=execution_id,
                unavailable_reason="The selected child execution is unavailable.",
            )
        execution = page.executions[0]
        assert execution.activity is not None
        lifecycle: Literal["pending", "running", "closed", "unavailable"] = (
            "running" if execution.persisted_status == "running" else "closed"
        )
        return ReviewView(
            lifecycle=lifecycle,
            kind="child",
            title=execution.subagent_name,
            summary=execution.activity.output_preview or execution.persisted_status,
            value=execution.model_dump(mode="json"),
            truncated=execution.activity.output_truncated,
        )

    async def _required_configuration(self) -> LoadedHarnessUiConfiguration:
        source = await self._configurations.current()
        if source is None:
            raise AppStateError(
                "No accepted Harness UI configuration is available.",
                code="configuration_unavailable",
            )
        return source


def _normalize_directory(value: Path) -> Path:
    path = value.expanduser().resolve(strict=True)
    if not path.is_dir():
        raise ValueError("launch directory must be a directory")
    return path


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _pending_summary(value: DeferredToolRequests | None) -> PendingDecisionSummary | None:
    if value is None:
        return None
    kinds: set[Literal["question", "approval", "external"]] = set()
    for request in (entry.target_call for entry in value.calls):
        kinds.add(
            "question"
            if client_tool_name(request, value.metadata.get(request.tool_call_id, {})) == "ask_user_question"
            else "external"
        )
    if value.approvals:
        kinds.add("approval")
    count = len(value.calls) + len(value.approvals)
    if not count:
        return None
    kind: Literal["question", "approval", "external", "mixed"] = next(iter(kinds)) if len(kinds) == 1 else "mixed"
    return PendingDecisionSummary(kind=kind, count=count)


def _latest_activity(
    thread: ThreadSummary,
    decision: PendingDecisionSummary | None,
    operation: RootOperationSummary | None,
    children: ChildStatusCounts,
    retained: ActivitySummary | None,
) -> ActivitySummary | None:
    if decision is not None:
        return ActivitySummary(kind="decision", text=f"{decision.count} {decision.kind} request(s) awaiting response")
    root_activity = thread.root_activity
    if root_activity.state is not RootActivityState.inactive:
        return ActivitySummary(kind="notice", text=f"Root operation {root_activity.state.value}")
    if operation is not None:
        if operation.failure is not None:
            return ActivitySummary(
                kind="failure",
                text=operation.failure.message,
                occurred_at=operation.completed_at,
            )
        return ActivitySummary(
            kind="assistant",
            text=f"Root operation {operation.status.value}",
            occurred_at=operation.completed_at,
        )
    if children.active:
        return ActivitySummary(kind="child", text=f"{children.active} child execution(s) active")
    return retained


def _scan_project_paths(
    project_id: str,
    roots: tuple[str, ...],
    query: str,
    limit: int,
    remote_aliases: tuple[str, ...] = (),
) -> tuple[tuple[ProjectPathCompletion, ...], bool]:
    normalized = query.strip().casefold()
    candidates: list[tuple[tuple[int, int, str], ProjectPathCompletion]] = []
    scanned = 0
    truncated = False
    for path, mount in zip(roots, local_root_aliases(roots, reserved=remote_aliases), strict=True):
        root = Path(path)
        for current, directories, files in os.walk(root, followlinks=False):
            directories[:] = sorted(item for item in directories if not (Path(current) / item).is_symlink())
            entries: list[tuple[str, Literal["file", "directory"]]] = [(item, "directory") for item in directories]
            entries.extend((item, "file") for item in sorted(files))
            for name, kind in entries:
                scanned += 1
                if scanned > _MAX_PATH_SCAN:
                    truncated = True
                    break
                path = Path(current) / name
                if path.is_symlink():
                    continue
                relative = path.relative_to(root).as_posix()
                haystack = f"{mount}:{relative}".casefold()
                position = haystack.find(normalized) if normalized else 0
                if position < 0:
                    continue
                display = f"{mount}:{relative}"
                candidates.append(
                    (
                        (position, len(relative), display.casefold()),
                        ProjectPathCompletion(
                            project_id=project_id,
                            mount=mount,
                            relative_path=relative,
                            kind=kind,
                            display=display,
                        ),
                    )
                )
            if truncated:
                break
        if truncated:
            break
    candidates.sort(key=lambda item: item[0])
    if len(candidates) > limit:
        truncated = True
    return tuple(item[1] for item in candidates[:limit]), truncated


def _skill_catalog_view(
    catalog: BoundSkillCatalog,
    *,
    context_kind: Literal["draft", "idle", "active"],
    thread_id: str | None,
    receipt_id: str | None = None,
) -> SkillCatalogView:
    items = tuple(
        SkillCatalogItemView(
            item_id=_digest(item.name, item.description, item.source_id, item.path),
            name=item.name,
            description=item.description,
            source_id=item.source_id,
            logical_path=item.path,
        )
        for item in catalog.items
    )
    return SkillCatalogView(
        catalog_id=_digest(*(item.item_id for item in items)),
        context_kind=context_kind,
        thread_id=thread_id,
        receipt_id=receipt_id,
        items=items,
    )


def _json_mapping(value: object | None) -> dict[str, JsonValue] | None:
    projected, omitted = _bounded_json(value)
    return projected if not omitted and isinstance(projected, dict) else None


def _bounded_json(value: object) -> tuple[JsonValue | None, bool]:
    try:
        projected = _JSON_ADAPTER.validate_python(value)
        encoded = json.dumps(projected, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > 64 * 1024:
            return None, True
        return projected, False
    except (TypeError, ValueError, ValidationError):
        return None, True


def _digest(*values: str) -> str:
    value = hashlib.sha256()
    for item in values:
        encoded = item.encode("utf-8")
        value.update(len(encoded).to_bytes(8, "big"))
        value.update(encoded)
    return value.hexdigest()


__all__ = ["TerminalProjectionService"]
