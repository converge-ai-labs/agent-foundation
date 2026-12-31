"""Turning a thread's eligible source into its next run.

`start_run` is the only function that creates a run; `accept` picks a queued source for it, and resume,
fork and spawn call it with their own source. A source arrives loaded and checked: the principal it runs as,
the revision and the options it runs with. Both are SQL-only and run under the caller's thread lock.
"""

from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from typing import Literal, cast

from a13n_harness.configuration import RunConfiguration
from a13n_logging import exception_details, get_logger
from sqlalchemy import and_, case, exists, func, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_provenance import AppProvenance
from a13n_service.execution_policy import ExecutionOverride, ExecutionPolicy, ToolExecutionOverride, matches
from a13n_service.infra.db import after_commit, now, transaction
from a13n_service.infra.errors import ServiceError, conflict, invalid
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.sweeps import item
from a13n_service.infra.telemetry import meter
from a13n_service.resources.agents import stored
from a13n_service.resources.agents.schemas import AgentConfig, AgentOverride
from a13n_service.resources.agents.service import (
    SelectedRevision,
    select_revision,
    validate_override,
)
from a13n_service.resources.agents.tables import AgentRow
from a13n_service.resources.agents.validation import require_subagent_tool_names
from a13n_service.runs import definitions, inbox, submission_errors
from a13n_service.runs.admission import AcceptedIntent
from a13n_service.runs.attachments import require_readable
from a13n_service.runs.budgets.admission import budget_exceeded, require_within_budget
from a13n_service.runs.environments.lifecycle import reserve
from a13n_service.runs.environments.mounts import (
    PRIMARY,
    adopt_mounts,
    child_environment_policy,
    freeze_mounts,
    has_primary,
    mount_environments,
    primary_mount,
    reserve_primary,
    thread_has_primary,
)
from a13n_service.runs.environments.schemas import MountCreate
from a13n_service.runs.findings.tables import AnalysisRow
from a13n_service.runs.memories.mounts import freeze_memories, inherited_cursors
from a13n_service.runs.memories.session_memory import inherit_defaults
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schemas import (
    EnvironmentMount,
    Failure,
    MessagePayload,
    RequestContext,
    Resume,
    RunOptions,
    RunOptionsInput,
    Trigger,
)
from a13n_service.runs.search import (
    SearchWarmupRequired,
    needs_warmup,
    retry_after_search_warmup,
    seed,
    vector,
    warm_for_text,
)
from a13n_service.runs.tables import InboxEntryRow, RunRow, SessionRow, ThreadRow
from a13n_service.runs.threads import lock_thread
from a13n_service.runs.webhooks import notify_subscribers
from a13n_service.tenancy.access import principal_for, require_active_workspace
from a13n_service.tenancy.app_plugins import policy as app_policy
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, WorkspaceScope, authorize
from a13n_service.tenancy.tables import OrganizationRow

logger = get_logger(__name__)

RUNS_ACCEPTED = meter.create_counter("a13n.runs.accepted", unit="{run}", description="Accepted runs by trigger")

# Entries examined per acceptance; rejected ones are failed, so a later call makes progress.
SCAN = 16


def eligible(thread: ThreadRow, last: RunRow | None) -> bool:
    """Ordinary queued input cannot resolve a wait; only an explicit resume can."""
    return thread.archived_at is None and thread.current_run_id is None and (last is None or last.status != "waiting")


def paused(last: RunRow | None) -> bool:
    """After a failed or cancelled run only an explicit action continues the thread."""
    return last is not None and last.status in inbox.PAUSED_RUN_STATUSES


async def require_message_source(session: AsyncSession, thread: ThreadRow, agent_id: str) -> None:
    """The managed analyst's ordinary product entry is an analysis command, not another chat message."""
    # Frozen inline graphs and internal inherited continuations keep their accepted contract.
    if thread.agent_snapshot is not None:
        return
    head = await session.get(AgentRow, agent_id)
    if head is not None and head.preset_kind == "finding":
        raise invalid("agent_id", "Start the Finding Agent through finding-analyses; use a custom copy for chat.")
    if (
        await session.scalar(
            select(AnalysisRow.id)
            .join(RunRow, AnalysisRow.run_id == RunRow.id)
            .where(RunRow.thread_id == thread.id)
            .limit(1)
        )
        is not None
    ):
        raise conflict("thread", thread.id, "managed_analysis")


async def run_revision(
    session: AsyncSession,
    runtime: Runtime,
    principal: Principal,
    scope: WorkspaceScope,
    agent_id: str,
    revision_id: str | None,
    overrides: AgentOverride | None,
    *,
    authority: ExecutionAuthority,
) -> tuple[SelectedRevision, AgentOverride | None]:
    """The revision a message selects, and its overrides validated against it as a run freezes them."""
    revision = await select_revision(session, scope.workspace_id, agent_id, revision_id)
    if overrides is not None:
        overrides = await validate_override(
            session,
            principal,
            scope,
            revision,
            overrides,
            authority=authority,
            registry=runtime.registry,
            plugins=runtime.plugins,
            max_agent_skills=runtime.settings.control.max_agent_skills,
        )
    return revision, overrides


async def _authorized(
    session: AsyncSession, runtime: Runtime, scope: WorkspaceScope, principal_id: str, authority: ExecutionAuthority
) -> Principal:
    """The principal with its current grants, which must still allow its frozen authority to run."""
    principal = await principal_for(session, runtime.access, principal_id, confinement=scope)
    authorize(principal, scope, "run", authority=authority)
    return principal


async def require_thread_tool_names(
    session: AsyncSession, thread: ThreadRow, revision: definitions.Definition, overrides: AgentOverride | None
) -> None:
    """Creation-disabled definitions can still expose controls in a Thread with children."""
    if thread.agent_snapshot is not None:
        return
    effective = stored.require_effective(revision.config, overrides, revision_id=revision.definition_id)
    if effective.subagents.mode == "async" and effective.client_tools:
        controls = await session.scalar(
            select(exists().where(ThreadRow.origin_thread_id == thread.id, ThreadRow.origin == "child"))
        )
        require_subagent_tool_names(effective, controls=bool(controls))


async def snapshot_options(session: AsyncSession, thread: ThreadRow, requested: RunOptionsInput) -> RunOptionsInput:
    """Retain snapshot execution bindings; reject explicit changes before accepting input."""
    previous = await session.get_one(RunRow, thread.current_run_id or thread.last_run_id or thread.origin_run_id)
    frozen = stored.require(RunOptions, previous.options, kind="run", id=previous.id)
    if not matches(frozen.execution, requested.execution):
        raise conflict("run", previous.id, "execution_policy_immutable")
    configuration = frozen.configuration or RunConfiguration()
    if (
        requested.configuration is not None
        and requested.configuration.resolve(configuration.private_network_access) != configuration
    ):
        raise conflict("run", previous.id, "run_configuration_immutable")
    if requested.max_usage is not None and requested.max_usage != frozen.max_usage:
        raise conflict("run", previous.id, "usage_limit_immutable")
    return requested.model_copy(
        update={
            **{field: getattr(frozen, field) for field in ("execution", "configuration", "max_usage")},
            "context": requested.context if requested.context is not None else frozen.context,
        }
    )


@dataclass(frozen=True, slots=True)
class Source:
    """What a run starts from, a queued entry or the answers resuming a waiting run, with the principal it runs
    as and the revision and options it runs with, loaded and checked by whoever built it."""

    trigger: Trigger
    principal: Principal
    authority: ExecutionAuthority
    revision: definitions.Definition
    revision_selection: Literal["pinned", "default", "inherited", "snapshot"]
    # Frozen: a message's overrides validated against `revision`; inherited options as their run froze them.
    options: RunOptionsInput
    # The digest of the options as submitted, which inherited sources keep from the run they come from.
    options_digest: str
    occurrence_trigger_entry_id: str | None = None
    entry: InboxEntryRow | None = None
    resume: Resume | None = None
    resumed_by_id: str | None = None
    request_key: str | None = None
    request_digest: str | None = None
    # A continuation keeps its Run-only primary rather than repeating fresh allocation.
    environment_mount: EnvironmentMount | None = None
    # New resource selections commit only with their first accepted Run.
    atomic_initial_acceptance: bool = False

    @classmethod
    def message(
        cls,
        entry: InboxEntryRow,
        trigger: Trigger,
        principal: Principal,
        revision: definitions.Definition,
        overrides: AgentOverride | None,
        *,
        options: RunOptionsInput | None = None,
    ) -> "Source":
        """A message whose principal the caller authorized and whose revision and overrides it validated."""
        submitted = stored.require(RunOptionsInput, entry.options, kind="inbox_entry", id=entry.id)
        options = options if options is not None else submitted
        return cls(
            trigger=trigger,
            principal=principal,
            authority=ExecutionAuthority.model_validate(entry.authority),
            revision=revision,
            revision_selection="snapshot"
            if isinstance(revision, definitions.SelectedSnapshot)
            else "pinned"
            if entry.agent_revision_id
            else "default",
            options=options.model_copy(update={"overrides": overrides}),
            # Snapshot limits inherit even when omitted; an explicit equal steer must compare with that limit.
            options_digest=(options if isinstance(revision, definitions.SelectedSnapshot) else submitted).digest(),
            occurrence_trigger_entry_id=entry.id if entry.schedule_occurrence_id is not None else None,
            entry=entry,
        )

    @classmethod
    async def load(
        cls, session: AsyncSession, runtime: Runtime, thread: ThreadRow, entry: InboxEntryRow, trigger: Trigger
    ) -> "Source":
        """A message as its principal's current grants and its agent's current revisions accept it now."""
        assert entry.agent_id is not None
        await require_message_source(session, thread, entry.agent_id)
        scope = WorkspaceScope(thread.organization_id, thread.workspace_id)
        authority = ExecutionAuthority.model_validate(entry.authority)
        principal = await _authorized(session, runtime, scope, entry.principal_id, authority)
        requested = stored.require(RunOptionsInput, entry.options, kind="inbox_entry", id=entry.id)
        overrides = requested.overrides
        if thread.agent_snapshot is not None:
            revision = await definitions.resolve(
                session, thread, entry.agent_id, entry.agent_revision_id, overrides, accepting=True
            )
            return cls.message(
                entry, trigger, principal, revision, None, options=await snapshot_options(session, thread, requested)
            )
        revision, overrides = await run_revision(
            session, runtime, principal, scope, entry.agent_id, entry.agent_revision_id, overrides, authority=authority
        )
        await require_thread_tool_names(session, thread, revision, overrides)
        return cls.message(entry, trigger, principal, revision, overrides)

    @classmethod
    async def inherited(
        cls,
        session: AsyncSession,
        runtime: Runtime,
        run: RunRow,
        trigger: Trigger,
        *,
        entry: InboxEntryRow | None = None,
        resume: Resume | None = None,
        resumed_by_id: str | None = None,
        request_key: str | None = None,
        request_digest: str | None = None,
    ) -> "Source":
        """Resume and child results continue with the identity, revision and options of an earlier run, while its
        principal's current grants allow them and its agent is not archived."""
        scope = WorkspaceScope(run.organization_id, run.workspace_id)
        authority = ExecutionAuthority.model_validate(run.authority)
        thread = await session.get_one(ThreadRow, run.thread_id)
        options = stored.require(RunOptions, run.options, kind="run", id=run.id)
        revision = await definitions.resolve(
            session, thread, run.agent_id, run.agent_revision_id, options.overrides, accepting=True
        )
        return cls(
            trigger=trigger,
            principal=await _authorized(session, runtime, scope, run.principal_id, authority),
            authority=authority,
            revision=revision,
            revision_selection="snapshot" if thread.agent_snapshot is not None else "inherited",
            options=options,
            environment_mount=(
                EnvironmentMount.model_validate(
                    next(mount for mount in run.environment_mounts if mount["name"] == PRIMARY)
                )
                if options.environment is not None and options.environment.mode != "none"
                else None
            ),
            options_digest=run.options_digest,
            occurrence_trigger_entry_id=run.occurrence_trigger_entry_id if trigger == "resume" else None,
            entry=entry,
            resume=resume,
            resumed_by_id=resumed_by_id,
            request_key=request_key,
            request_digest=request_digest,
        )


async def _run(session: AsyncSession, run_id: str | None) -> RunRow | None:
    return await session.get(RunRow, run_id) if run_id is not None else None


async def parent_of(
    session: AsyncSession, thread: ThreadRow
) -> tuple[RunRow | None, Literal["root", "continue", "fork"]]:
    """Initial history has one rule: this thread's last sealed run, whatever its outcome, else a fork's origin, else
    empty."""
    if thread.last_run_id is not None:
        return await _run(session, thread.last_run_id), "continue"
    if thread.origin == "fork":
        return await _run(session, thread.origin_run_id), "fork"
    return None, "root"


@dataclass(frozen=True, slots=True)
class Delegation:
    """Where a run stands in its delegation chain."""

    # The run the chain started from; children share its allowance, so a budget cannot be escaped by spawning.
    root_run_id: str
    # How many delegations deep the run's thread is; a thread that is not a child is at depth 0.
    depth: int


async def delegation(session: AsyncSession, thread: ThreadRow, run_id: str) -> Delegation:
    """Follow run `run_id` of `thread` up through the runs that spawned its child threads."""
    depth = 0
    while thread.origin == "child" and thread.origin_run_id is not None:
        origin = await session.get(RunRow, thread.origin_run_id)
        parent_thread = await session.get(ThreadRow, origin.thread_id) if origin else None
        if origin is None or parent_thread is None:
            break
        run_id, thread, depth = origin.id, parent_thread, depth + 1
    return Delegation(root_run_id=run_id, depth=depth)


async def primary_source(
    session: AsyncSession, thread: ThreadRow, config: AgentConfig
) -> str | MountCreate | EnvironmentMount | None:
    """Select an absent primary for both message admission and run acceptance.

    A root uses the agent's default instance or template. A child uses its spawning
    edge's policy, never the child agent's default: a dedicated template or the
    parent's primary mount, available after the parent's acceptance reserves it.
    """
    if thread.agent_snapshot is not None:
        return None
    if thread.origin != "child":
        if config.default_environment_id is not None:
            return MountCreate(name=PRIMARY, environment_id=config.default_environment_id)
        return config.default_environment_template_id
    policy = await child_environment_policy(session, thread)
    assert thread.origin_thread_id is not None
    if policy.mode == "shared":
        return await primary_mount(session, thread.origin_thread_id)
    return policy.template_id


async def start_run(
    session: AsyncSession,
    runtime: Runtime,
    thread: ThreadRow,
    source: Source,
    *,
    preallocated_id: str | None = None,
    realtime_transport: str | None = None,
    retry_cold_search: bool = False,
) -> RunRow:
    """Create the accepted run. The caller holds the thread lock and has checked eligibility.

    Every check that can refuse the source, admission included, runs before any row the caller loaded changes,
    so a refusal rolled back by the caller's savepoint leaves its thread and entries as they were.
    """
    payload = source.resume.input if source.resume is not None else None
    if source.entry is not None and source.entry.kind == "message":
        payload = MessagePayload.model_validate(source.entry.input)
    search_text = payload.text() if payload is not None else ""
    if needs_warmup(search_text, runtime.settings.run_search):
        if retry_cold_search:
            raise SearchWarmupRequired()
        # App SDK callers can own the surrounding transaction. Never load the dictionary on their event loop.
        await warm_for_text(search_text, runtime.settings.run_search)
    scope = WorkspaceScope(thread.organization_id, thread.workspace_id)
    await require_active_workspace(session, thread.workspace_id)
    principal, revision, options = source.principal, source.revision, source.options
    organization = await session.get_one(OrganizationRow, thread.organization_id)
    app_activation = runtime.apps.capture(app_policy(organization.settings), organization.version)
    from a13n_service.providers.realtime import PROTOCOLS
    from a13n_service.resources.models.service import resolve_model

    effective = stored.require_effective(revision.config, options.overrides, revision_id=revision.definition_id)
    inherited = source.revision_selection in {"inherited", "snapshot"} or source.trigger == "spawned"
    requested = options.configuration
    network_access = requested.private_network_access if requested is not None else None
    if network_access is None:
        network_access = runtime.settings.providers.private_network_access
        if not inherited:
            owner = await session.get_one(SessionRow, thread.session_id)
            network_access = owner.private_network_access or effective.private_network_access or network_access
    configuration = (
        requested.resolve(network_access)
        if requested is not None
        else RunConfiguration(private_network_access=network_access)
    )
    if (
        not inherited
        and configuration.private_network_access == "allow_local"
        and runtime.endpoint_policy.private_network_ceiling == "deny"
    ):
        raise invalid(
            "configuration.private_network_access",
            "private_network_access_denied",
            message="The Service operator does not allow Runs to connect directly to private networks.",
        )
    model = await resolve_model(
        session,
        principal,
        scope,
        effective.model,
        authority=source.authority,
        registry=runtime.registry,
        activation=app_activation,
    )
    if runtime.registry.app_owners:
        from a13n_service.resources.agents.definition import discovered_connections
        from a13n_service.resources.agents.toolsets import web_tools
        from a13n_service.resources.connections.runtime import resolve_connections
        from a13n_service.runs.agent import resolve as resolve_agent
        from a13n_service.runs.web import resolve_web

        resolved = await resolve_agent(
            session,
            principal,
            scope,
            revision,
            authority=source.authority,
            override=options.overrides,
            registry=runtime.registry,
            activation=app_activation,
        )
        for node in resolved.agents():
            await resolve_connections(
                session,
                principal,
                scope,
                node.config.connection_tools,
                thread.mcp_headers,
                authority=source.authority,
                discovered=discovered_connections(node.config, node.connections),
                registry=runtime.registry,
                activation=app_activation,
            )
            await resolve_web(
                session,
                principal,
                scope,
                web_tools(node.config.toolsets),
                authority=source.authority,
                registry=runtime.registry,
                activation=app_activation,
            )
    if (source.trigger == "realtime") != (model.config.model_api in PROTOCOLS):
        raise invalid("model", "Realtime models require a realtime conversation")
    if realtime_transport == "webrtc" and not PROTOCOLS[model.config.model_api].webrtc:
        raise invalid("transport", "The selected model does not support WebRTC")
    if source.revision_selection not in {"inherited", "snapshot"}:
        policy = ExecutionPolicy().overlay(
            ExecutionOverride(
                tools=ToolExecutionOverride(
                    foreground_wait_seconds=runtime.settings.tool_executions.foreground_wait_seconds
                )
            ),
            revision.config.execution,
            ExecutionOverride.model_validate(thread.execution or {}),
            options.execution,
        )
        options = options.model_copy(update={"execution": policy.override()})
    parent, lineage = await parent_of(session, thread)
    # The last accepted Run is this Thread's durable context head. Completion
    # provenance still owns authority/options, but cannot restore an older context.
    # Forks start a separate scope; children receive their initial parent snapshot.
    if thread.last_run_id is not None and (
        options.context is None
        or source.trigger
        in {"resume", "tool_result", "child_result", "child_message", "browser_handback", "desktop_handback"}
    ):
        latest = await session.get_one(RunRow, thread.last_run_id)
        context = stored.require(RunOptions, latest.options, kind="run", id=latest.id).context
        options = options.model_copy(update={"context": context or RequestContext()})
    # Browser locks precede Environment locks, including those taken for primary selection.
    from a13n_service.runs.browsers.service import freeze as freeze_browser

    browser_bindings = await freeze_browser(
        session,
        principal,
        thread,
        source.authority,
        registry=runtime.registry,
        activation=app_activation,
        inherited=parent if source.trigger == "resume" else None,
        handback_origin=(
            await _run(session, source.entry.origin_run_id)
            if source.trigger == "browser_handback" and source.entry is not None
            else None
        ),
    )
    # An instance reserved here is a new row that a refusal discards with it; freezing checks the mounts are usable.
    primary_override: EnvironmentMount | MountCreate | None = source.environment_mount
    selection = options.environment
    if selection is not None and selection.mode != "none" and primary_override is None:
        if selection.mode == "fresh":
            instance = await reserve(
                session,
                principal,
                scope,
                selection.template_id,
                registry=runtime.registry,
                activation=app_activation,
                limit=runtime.settings.environments.managed_count,
                provenance=AppProvenance(thread.app_id, thread.app_context) if thread.app_id else None,
            )
            environment_id = instance.id
        else:
            environment_id = selection.environment_id
        primary_override = MountCreate(
            name=PRIMARY,
            environment_id=environment_id,
            session_binding=selection.session_binding,
            session_configuration=selection.session_configuration,
            working_directory=selection.working_directory,
            permission_ceiling=selection.permission_ceiling,
        )
    if selection is None and not await thread_has_primary(session, thread):
        primary = await primary_source(session, thread, revision.config)
        if isinstance(primary, MountCreate):
            await mount_environments(
                session,
                thread,
                [primary],
                principal=principal,
                registry=runtime.registry,
                activation=app_activation,
                default_session_configuration=revision.config.default_session_configuration,
            )
        elif isinstance(primary, EnvironmentMount):
            await adopt_mounts(session, thread, [primary])
        elif primary is not None:
            await reserve_primary(
                session,
                principal,
                thread,
                template_id=primary,
                registry=runtime.registry,
                activation=app_activation,
                limit=runtime.settings.environments.managed_count,
                session_configuration=revision.config.default_session_configuration,
            )
    mounts = await freeze_mounts(
        session,
        runtime,
        thread,
        principal=principal,
        primary=primary_override,
        omit_primary=selection is not None and selection.mode == "none",
        default_session_configuration=revision.config.default_session_configuration,
        authority=source.authority,
        activation=app_activation,
        # A desktop handback requires the original target and already holds its exclusive lock.
        recreation_limit=None if source.trigger == "desktop_handback" else runtime.settings.environments.managed_count,
    )
    if source.trigger == "desktop_handback" and source.entry is not None:
        # Eligibility proved the desired mount still equals its originating frozen binding.
        # Preserve that exact value rather than constructing a new binding from later selection.
        frozen = source.entry.input["mount"]
        mounts = [frozen if mount["name"] == frozen["name"] else mount for mount in mounts]
    if payload is not None:
        await require_readable(
            session,
            principal,
            scope,
            revision,
            options.overrides,
            payload,
            authority=source.authority,
            primary=has_primary(mounts),
            registry=runtime.registry,
            activation=app_activation,
        )
    run_id = preallocated_id or new_object_id("run")
    await require_within_budget(
        session, workspace_id=thread.workspace_id, agent_id=revision.agent_id, principal_id=principal.id
    )
    if runtime.admission is not None:
        await runtime.admission.accept(
            session,
            AcceptedIntent(
                organization_id=thread.organization_id,
                workspace_id=thread.workspace_id,
                session_id=thread.session_id,
                thread_id=thread.id,
                run_id=run_id,
                principal_id=principal.id,
                agent_id=revision.agent_id,
                agent_revision_id=revision.revision_id,
                trigger=source.trigger,
                root_run_id=(await delegation(session, thread, run_id)).root_run_id,
            ),
        )
    if thread.purpose == "conversation":
        await inherit_defaults(session, thread.session_id, revision.config.memory)
    memories = await freeze_memories(
        session,
        thread,
        effective.memory_mounts,
        limit=runtime.settings.memory.mounts_per_thread,
        registry=runtime.registry,
        activation=app_activation,
    )
    from a13n_service.runs.environments.contexts import prepare as prepare_context

    await prepare_context(session, thread)
    current = await now(session)
    # The transaction can predate a competing admission. Order history under the Thread lock, even on a clock tie.
    created_at = current
    if parent is not None and lineage == "continue":
        created_at = max(current, parent.created_at + timedelta(microseconds=1))
    frozen_options = options.model_dump(mode="json", exclude_none=True, exclude={"configuration"})
    if options.overrides is not None and options.overrides.compaction_model is None:
        # Null clears the target; omission inherits the revision's selection.
        frozen_options["overrides"]["compaction_model"] = None
    run = RunRow(
        id=run_id,
        created_at=created_at,
        updated_at=created_at,
        app_id=thread.app_id,
        app_context=thread.app_context,
        trigger_app_id=source.entry.app_id if source.entry is not None else None,
        organization_id=thread.organization_id,
        workspace_id=thread.workspace_id,
        session_id=thread.session_id,
        thread_id=thread.id,
        agent_id=revision.agent_id,
        agent_revision_id=revision.revision_id,
        revision_selection=source.revision_selection,
        principal_id=principal.id,
        authority=source.authority.model_dump(mode="json"),
        options={
            **frozen_options,
            "configuration": configuration.model_dump(mode="json", exclude_none=True),
        },
        app_activation=app_activation.model_dump(mode="json"),
        options_digest=source.options_digest,
        # Frozen here: the thread's headers apply to this run even if the thread is edited later.
        mcp_headers=thread.mcp_headers,
        environment_mounts=mounts,
        browser_bindings=browser_bindings,
        memory_mounts=memories,
        memory_cursors=inherited_cursors(parent, memories),
        source_entry_id=source.entry.id if source.entry is not None else None,
        occurrence_trigger_entry_id=source.occurrence_trigger_entry_id,
        resume=source.resume.model_dump(mode="json") if source.resume is not None else None,
        resumed_by_id=source.resumed_by_id,
        request_key=source.request_key,
        request_digest=source.request_digest,
        trigger=source.trigger,
        lineage=lineage,
        parent_run_id=parent.id if parent is not None else None,
        search_vector=vector(
            seed(
                search_text,
                source.entry.id if source.entry else run_id,
                runtime.settings.run_search,
            ).counts
        ),
        status="accepted",
        available_at=current,
        max_attempts=1 if source.trigger == "realtime" else runtime.settings.worker.max_attempts,
        labels=dict(options.labels),
    )
    session.add(run)
    await session.flush()
    if source.entry is not None:
        inbox.assign(session, source.entry, run, at=current)
    thread.current_run_id = run.id
    if thread.purpose == "conversation":
        # The first accepted input names an untitled Session; the savepoint discards it with a refusal.
        first_input = " ".join(payload.text().split())[:256] if payload is not None else ""
        untitled = and_(SessionRow.title.is_(None), SessionRow.last_run_id.is_(None))
        await session.execute(
            update(SessionRow)
            .where(SessionRow.id == thread.session_id)
            .values(
                last_run_id=run.id,
                updated_at=func.clock_timestamp(),
                title=case((untitled, first_input or None), else_=SessionRow.title),
            )
        )
    await session.flush()
    await notify_subscribers(session, runtime, run, ["run.accepted"], at=current)
    runtime.wake_workers(session)
    after_commit(session, partial(_accepted, run.id, thread.id, source.trigger))
    return run


async def _accepted(run_id: str, thread_id: str, trigger: Trigger) -> None:
    # Within a request, the record also carries its request ID: the link from a request to the run it started.
    RUNS_ACCEPTED.add(1, {"trigger": trigger})
    logger.info("Run accepted", extra={"run_id": run_id, "thread_id": thread_id, "trigger": trigger})


async def _source(
    session: AsyncSession, runtime: Runtime, thread: ThreadRow, entry: InboxEntryRow, explicit: Source | None
) -> Source:
    if explicit is not None and entry is explicit.entry:
        return explicit
    if entry.kind == "message":
        return await Source.load(session, runtime, thread, entry, "queued")
    if entry.kind in {"browser_handback", "desktop_handback"}:
        from a13n_service.runs.notices import require_notice

        await require_notice(session, runtime, entry)
        origin = await session.get_one(RunRow, entry.origin_run_id)
        return await Source.inherited(
            session,
            runtime,
            origin,
            "browser_handback" if entry.kind == "browser_handback" else "desktop_handback",
            entry=entry,
        )
    # The thread is idle, so the origin is sealed; it committed its spawning call before the child could exist.
    origin = await session.get_one(RunRow, entry.origin_run_id)
    assert entry.kind in {"tool_result", "child_result", "child_message"}
    return await Source.inherited(session, runtime, origin, cast(Trigger, entry.kind), entry=entry)


async def accept(
    session: AsyncSession,
    runtime: Runtime,
    thread: ThreadRow,
    *,
    explicit: Source | None = None,
    retry_cold_search: bool = False,
) -> RunRow | None:
    """Start the thread's next run from its eligible queued source, if any. Rejected entries fail in place.

    `explicit` is the source of the entry the caller just appended, already loaded and checked. A transient
    refusal aborts the transaction so the caller or sweep can retry. A first Entry submitted with
    atomic initial resources also aborts on acceptance refusal so the caller can roll back the new Thread.
    """
    last = await _run(session, thread.last_run_id)
    if not eligible(thread, last):
        return None
    if paused(last) and explicit is not None and explicit.entry is not None:
        entries = [explicit.entry]
    else:
        # An explicit external response can wake a paused thread. Other queued work still cannot.
        entries = await inbox.pending_entries(
            session, thread.id, limit=SCAN, auto_start=True, external_only=paused(last)
        )
    for entry in entries:
        try:
            source = await _source(session, runtime, thread, entry, explicit)
            async with session.begin_nested():
                return await start_run(session, runtime, thread, source, retry_cold_search=retry_cold_search)
        except ServiceError as error:
            if budget_exceeded(error):
                if explicit is not None and entry is explicit.entry:
                    raise
                # A threshold is temporary. Keep this durable entry eligible for the next sweep.
                return None
            if (
                submission_errors.is_transient(error)
                or submission_errors.is_internal(error)
                or (explicit is not None and entry is explicit.entry and explicit.atomic_initial_acceptance)
            ):
                raise
            inbox.fail(entry, Failure.of(error), at=await now(session))
        await session.flush()
    return None


async def advance(runtime: Runtime, thread_id: str, *, skip_locked: bool = False) -> None:
    """Successor acceptance in its own transaction after a seal or delivery; the sweep covers a lost call."""

    async def advance_once() -> None:
        async with transaction(runtime.storage) as session:
            thread = await lock_thread(session, thread_id, skip_locked=skip_locked)
            if thread is not None:
                await accept(session, runtime, thread, retry_cold_search=True)

    try:
        with item("advance_threads"):
            await retry_after_search_warmup(advance_once)
    except Exception as error:
        # The preceding operation is already committed. The sweep retries this independent transaction.
        logger.warning(
            "Thread advance failed", extra={"thread_id": thread_id, "exception_details": exception_details(error)}
        )
        return


class ThreadAdvancer:
    """Sweep idle threads with eligible input, in rotating ID order.

    Waiting Threads require a resume. A failed or cancelled Thread requires an explicit external response
    to advance queued input. Filter ineligible Threads before the batch limit.
    """

    def __init__(self, runtime: Runtime, *, batch: int):
        self.runtime, self.batch = runtime, batch
        self.after = ""

    async def __call__(self) -> None:
        pending = (
            select(InboxEntryRow.thread_id)
            .where(InboxEntryRow.status == "pending", InboxEntryRow.thread_id > self.after, inbox.auto_startable())
            .distinct()
            .order_by(InboxEntryRow.thread_id)
            .subquery()
        )
        # Keep eligibility as a per-candidate lookup: LIMIT prevents PostgreSQL from flattening
        # the join into a scan of historical idle threads. The batch limit belongs after this filter.
        eligible = (
            select(ThreadRow.id)
            .where(
                ThreadRow.id == pending.c.thread_id,
                ThreadRow.current_run_id.is_(None),
                ThreadRow.archived_at.is_(None),
                ~exists().where(
                    RunRow.id == ThreadRow.last_run_id,
                    or_(
                        RunRow.status == "waiting",
                        and_(
                            RunRow.status.in_(("failed", "cancelled")),
                            ~exists(
                                select(InboxEntryRow.id)
                                .where(
                                    InboxEntryRow.thread_id == ThreadRow.id,
                                    InboxEntryRow.status == "pending",
                                    inbox.external_response(),
                                    inbox.auto_startable(),
                                )
                                .correlate(ThreadRow)
                            ),
                        ),
                    ),
                ),
            )
            .limit(1)
            .lateral()
        )
        async with transaction(self.runtime.storage) as session:
            ids = (
                await session.scalars(
                    select(pending.c.thread_id).join(eligible, true()).order_by(pending.c.thread_id).limit(self.batch)
                )
            ).all()
        self.after = ids[-1] if len(ids) == self.batch else ""
        for thread_id in ids:
            await advance(self.runtime, thread_id, skip_locked=True)
