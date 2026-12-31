"""One fresh root Harness execution and continuation publication."""

from __future__ import annotations

import asyncio
import errno
from collections import OrderedDict
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager, nullcontext, suppress
from dataclasses import dataclass, field, fields, is_dataclass, replace
from datetime import UTC, datetime
from functools import cached_property, partial
from pathlib import Path
from sys import getsizeof
from tempfile import TemporaryDirectory
from time import monotonic
from typing import TYPE_CHECKING, Any, Literal, TypedDict
from uuid import uuid4

from a13n_harness import (
    AgentIdentityRef,
    AgentInstanceContext,
    CodeActStateOwner,
    DeferredToolRequests,
    DeferredToolResume,
    HarnessEvent,
    HarnessRunResult,
    HarnessRunResultEvent,
    HarnessState,
    PostRunSession,
    RunBindings,
    RunModelResolver,
)
from a13n_harness import __version__ as harness_version
from a13n_harness._context_recovery import INPUT_PROVENANCE
from a13n_harness.acp import AcpError
from a13n_harness.capabilities import AskUserQuestionRequest, UserQuestionAnswers
from a13n_harness.capabilities.browser import BrowserBinding, BrowserUseCapability
from a13n_harness.capabilities.memory import clear_file_memory_observations
from a13n_harness.capabilities.skills import BoundSkillCatalog, SkillCatalogResolvedEvent, SkillsCapability
from a13n_harness.content import request_input_content
from a13n_harness.context import AgentContext
from a13n_harness.environment.dynamic import DynamicEnvironmentCapability
from a13n_harness.errors import HarnessError, ModelResolutionError
from a13n_harness.input import RunInputFactory, RunInputValue, RunPreparationContext
from a13n_harness.observation import record_span_metadata
from a13n_harness.pricing import get_current_pricing_catalog
from a13n_harness.side_prefix import PrefixSnapshot
from a13n_harness.usage import UsageDeltaReporter, UsageReporter, UsageSnapshot
from a13n_logging import get_logger
from anyio import CancelScope, CapacityLimiter, get_cancelled_exc_class, to_thread
from opentelemetry.trace import StatusCode
from pydantic_ai import RunContext, ToolDenied, ToolFailed
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import (
    AgentStreamEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    UserPromptPart,
)
from pydantic_ai.tools import DeferredToolApprovalResult, ToolApproved

from a13n_harness_ui.acp_saved_selection import saved_acp_selection_matches
from a13n_harness_ui.acp_sessions import (
    AcpCommand,
    AcpOption,
    AcpOptionChange,
    AcpSessions,
    AcpSessionState,
    acp_display_option_ids,
    acp_model_needs_discovery,
    acp_option_labels,
    acp_options_scope,
    acp_session_deadline,
    acp_session_digest,
    open_local_acp,
    resolve_local_transport,
    restore_side_acp_options,
)
from a13n_harness_ui.app_plugin_types import AppIngress
from a13n_harness_ui.bot_environments import BotEnvironmentsCapability
from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.browser import HostBrowserBackend, HostBrowsers
from a13n_harness_ui.browser_context import BrowserContextCapability
from a13n_harness_ui.capability_runtime import production_run_bindings
from a13n_harness_ui.compaction import BackgroundCompaction
from a13n_harness_ui.composition import (
    CompositionAcceptanceService,
    PublishedRunComposition,
    ResolvedRunComposition,
    RunCompositionService,
    ThreadCompositionSelection,
)
from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedAgentNode
from a13n_harness_ui.configuration import LoadedHarnessUiConfiguration, canonical_digest
from a13n_harness_ui.conversation import ConversationExcerpt, ExcerptCollector, checkpoint_excerpt
from a13n_harness_ui.device_browser import DeviceBrowserBackend, DeviceBrowsers, unavailable_browser_binding
from a13n_harness_ui.diagnostics import exception_feedback
from a13n_harness_ui.directory_aliases import local_root_aliases
from a13n_harness_ui.display_history import (
    DisplayHistory,
    DisplayHistoryCollector,
    DisplayPublication,
    detach_display_history,
    saved_display_history,
    with_display_history,
)
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch
from a13n_harness_ui.environment_profiles import FULL_CONTROL_PROFILE, FULL_CONTROL_PROFILE_ID
from a13n_harness_ui.environment_runtime import EnvironmentFinalization, EnvironmentRunService
from a13n_harness_ui.errors import HarnessUiError, RunCoordinationError, ThreadError
from a13n_harness_ui.extensions.catalog import create_skill_manager
from a13n_harness_ui.external_context import ExternalContext
from a13n_harness_ui.goal import GoalCapability, GoalState, GoalView, project_goal, saved_goal, with_goal
from a13n_harness_ui.input_prediction import InputPredictionPlugin, thread_supports_prediction
from a13n_harness_ui.latency import report_dispatch
from a13n_harness_ui.live import HarnessUiLiveHub, HarnessUiSummaryHub
from a13n_harness_ui.mcp_runtime.inputs import Inputs
from a13n_harness_ui.memory import MemoryOrganizationRun
from a13n_harness_ui.model_accounts.models import MainAccountSelection
from a13n_harness_ui.model_accounts.provenance import MainAccountCapability
from a13n_harness_ui.model_runtime import HarnessUiModelResolver, SubscriptionSource
from a13n_harness_ui.notification_origin import origin_browser
from a13n_harness_ui.observation import (
    phase,
    record_configuration,
    record_output,
    record_phase_result,
    record_skill_event,
)
from a13n_harness_ui.pending_prompt import PendingPrompt, SubmittedPrompt
from a13n_harness_ui.restart import GracefulRestart, RestartPauseCapability
from a13n_harness_ui.restart_models import RestartItem
from a13n_harness_ui.root_checkpoint import RootCheckpointCapability
from a13n_harness_ui.root_input import RootInputFiles, detach_input
from a13n_harness_ui.root_inputs import StrictRootInputs
from a13n_harness_ui.schedules.models import ScheduleOrigin
from a13n_harness_ui.side import SideRunner, SideSession, acp_side_runner, native_runner
from a13n_harness_ui.storage import (
    Continuation,
    LocalStore,
    ObjectKind,
    ObjectRef,
    StoredThreadInitialState,
    Thread,
    ThreadConfigurationMutation,
)
from a13n_harness_ui.storage.checkpoint_lock import checkpoint_lock
from a13n_harness_ui.storage.continuations import publish_continuation, remove_continuation
from a13n_harness_ui.storage.contracts import DIRECTORY_FIELDS, StoredDeferredInput, ThreadExecution, ThreadReadModel
from a13n_harness_ui.storage.display import DisplayArchive, prepare_display
from a13n_harness_ui.storage.display_index import DisplayHeader
from a13n_harness_ui.storage.read_models import project_continuation
from a13n_harness_ui.storage.tool_executions import completion_ids, execution_composition, state_completion_ids
from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator
from a13n_harness_ui.surfaces import ApprovalDecision, ExternalToolResult, RunModelOverrides, ThreadDeferredResponse
from a13n_harness_ui.thread_files import ThreadFiles
from a13n_harness_ui.thread_service import (
    MessageRewind,
    ThreadService,
    resolve_working_directories,
    side_parent_supported,
)
from a13n_harness_ui.thread_work import ThreadWorkService
from a13n_harness_ui.tool_evidence import ToolEvidenceCollector
from a13n_harness_ui.tool_executions import ToolExecutions
from a13n_harness_ui.tool_images import ToolImageCollector

if TYPE_CHECKING:
    from a13n_harness import HarnessRunStream

    from a13n_harness_ui.acp_execution import AcpTurn
    from a13n_harness_ui.composition.reconstruction import AgentReconstructor
    from a13n_harness_ui.mcp_apps.snapshots import AppSnapshots
    from a13n_harness_ui.session_mcp import InboundAcpScope


@dataclass(frozen=True, slots=True)
class RootContinuationSelection:
    status: Literal["selected", "not_available", "failed"]
    reference: ObjectRef | None = None
    error: Exception | None = None


@dataclass(frozen=True, slots=True)
class RootRunOutcome:
    result: HarnessRunResult[str | None]
    environment: EnvironmentFinalization
    continuation: RootContinuationSelection
    composition: ObjectRef
    interaction_timeout_seconds: float = 120.0
    post_run: PostRunSession | None = None
    prediction_resolver: HarnessUiModelResolver | None = None
    usage_reporter: UsageReporter | UsageDeltaReporter | None = None
    visible_reply: str | None = None
    quiet_completion: bool = False

    def post_run_model_resolver(self, account: MainAccountSelection | None) -> RunModelResolver | None:
        if self.prediction_resolver is None:
            return None
        resolver = self.prediction_resolver.fresh()

        async def resolve(context, model_id):
            recipe = resolver.configured_models.get(model_id)
            prediction_account = (
                account.account_id if account and recipe and recipe.model_id == account.model_id else None
            )
            return await resolver.resolve(
                model_id, thread_id=context.deps.thread_id, prediction=True, prediction_account=prediction_account
            )

        return resolve


@dataclass(frozen=True, slots=True)
class BrowserRunCatalog:
    bindings: tuple[BrowserBinding, ...] = ()
    context: BrowserContextCapability | None = None


@dataclass(frozen=True, slots=True)
class RootRunAdmission:
    """Detached input captured before scheduling, with no live Environment resources."""

    thread: Thread
    source: LoadedHarnessUiConfiguration
    published: PublishedRunComposition
    previous_state: HarnessState
    deferred_resume: DeferredToolResume | None
    prompt: RunInputValue | None
    response: ThreadDeferredResponse | None
    memory_positions: dict[str, str | None] = field(default_factory=dict)
    organization: MemoryOrganizationRun | None = None
    resume_usage: bool = False
    resume_from_restart: bool = False
    task_input: bool = False
    display: DisplayArchive | None = None
    browser_catalog: BrowserRunCatalog = field(default_factory=BrowserRunCatalog, repr=False)
    external_context: ExternalContext = field(default_factory=ExternalContext, repr=False)
    acp_state: AcpSessionState | None = field(default=None, repr=False)
    strict_inputs: StrictRootInputs | None = field(default=None, repr=False)
    run_capabilities: tuple[AbstractCapability[AgentContext], ...] = field(default=(), repr=False)
    inbound_acp: InboundAcpScope | None = field(default=None, repr=False)
    schedule_origin: ScheduleOrigin | None = None
    schedule_receipt_id: str | None = None
    interactive_schedules: bool = False
    compact_instruction: str | None = None
    pending_prompt: PendingPrompt | None = field(default=None, repr=False)

    @property
    def restart_eligible(self) -> bool:
        return (
            self.organization is None
            and self.compact_instruction is None
            and self.thread.thread_id != BOT_THREAD_ID
            and self.published.value.root.source_kind not in {"bot", "live"}
        )


class _SideBoundaryReached(HarnessError):
    pass


@dataclass(frozen=True, slots=True)
class _WarmSidePrefix:
    snapshot: PrefixSnapshot
    resolver: HarnessUiModelResolver | None
    account: MainAccountSelection | None
    continuation_id: str | None = None


_SIDE_PREFIX_BYTES = 256 * 1024 * 1024
_SIDE_PREFIX_TTL = 15 * 60
_SIDE_PREFIX_LIMIT = 64


def _prefix_size(snapshot: PrefixSnapshot) -> int:
    # Estimate the retained history, settings and tool declarations without
    # serializing binary parts or walking live model/transport objects.
    pending: list[object] = [snapshot.messages, snapshot.settings, snapshot.parameters]
    seen: set[int] = set()
    size = 0
    while pending and size <= _SIDE_PREFIX_BYTES:
        item = pending.pop()
        identity = id(item)
        if identity in seen:
            continue
        seen.add(identity)
        size += getsizeof(item)
        if isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, (tuple, list, set, frozenset)):
            pending.extend(item)
        elif is_dataclass(item) and not isinstance(item, type):
            pending.extend(getattr(item, member.name) for member in fields(item))
    return size


def _continuation_id(thread: Thread) -> str | None:
    return thread.continuation.logical_digest if thread.continuation else None


_InputCommitment = Literal["absent", "partial", "complete"]


def _native_input_commitment(history: Sequence[ModelMessage], prompt: SubmittedPrompt, run_id: str) -> _InputCommitment:
    """Check the actual model state when the first request checkpoint could not be selected."""
    expected = set(prompt.expected_indices)
    found = False
    for request in reversed(history):
        if not isinstance(request, ModelRequest):
            continue
        indices = set()
        for item in request_input_content(request):
            metadata = item.metadata
            if not metadata.display or metadata.source_id != prompt.source_id:
                continue
            annotations = metadata.model_extra or {}
            # A client may reuse a display source ID. Part provenance survives request merging.
            provenance = annotations.get(INPUT_PROVENANCE)
            if not isinstance(provenance, dict) or provenance.get("run_id") != run_id:
                continue
            found = True
            ui = annotations.get("harness_ui")
            composer = ui.get("composer") if isinstance(ui, dict) else None
            index = composer.get("index") if isinstance(composer, dict) else None
            if type(index) is int:
                indices.add(index)
        if indices and indices == expected:
            return "complete"
    return "partial" if found else "absent"


class _PromptSelection(TypedDict, total=False):
    execution_id: str
    input_committed: bool
    input_may_have_dispatched: bool


def _prompt_selection(
    pending: PendingPrompt | None,
    collector: DisplayHistoryCollector,
    frozen: DisplayHistory | None,
    *,
    may_have_dispatched: bool = False,
) -> _PromptSelection:
    if pending is None:
        return {}
    commitment = (
        collector.input_commitment(frozen, pending.payload.source_id, pending.payload.expected_indices)
        if frozen is not None
        else "absent"
    )
    return {
        "execution_id": pending.execution_id,
        "input_committed": commitment == "complete",
        "input_may_have_dispatched": may_have_dispatched or commitment == "partial",
    }


class RootRunExecutor:
    """Execute one coordinator-admitted root input with fresh native collaborators."""

    def __init__(
        self,
        *,
        store: LocalStore,
        threads: ThreadService,
        configurations: CompositionAcceptanceService,
        compositions: RunCompositionService,
        agent_reconstructor: Callable[[], AgentReconstructor],
        environment_service: EnvironmentRunService,
        subagent_operator: HarnessUiSubagentOperator | None = None,
        subscription_sources: Mapping[str, SubscriptionSource] | None = None,
        live_hub: HarnessUiLiveHub | None = None,
        summary_hub: HarnessUiSummaryHub | None = None,
        cleanup_timeout_seconds: float = 30.0,
        thread_files: ThreadFiles | None = None,
        work: ThreadWorkService | None = None,
        restart_coordinator: GracefulRestart | None = None,
        mcp_apps: AppSnapshots | None = None,
        browsers: HostBrowsers | None = None,
        device_browsers: DeviceBrowsers | None = None,
        tool_executions: ToolExecutions | None = None,
        compaction: BackgroundCompaction | None = None,
        unattended: bool = False,
        input_prediction: InputPredictionPlugin | None = None,
        acp_inputs: Inputs | None = None,
    ) -> None:
        self._side_prefixes: OrderedDict[str, tuple[_WarmSidePrefix, int, float]] = OrderedDict()
        self._side_prefix_bytes = 0
        self._acp_inputs = acp_inputs
        self.acp_sessions = AcpSessions(on_options_change=self._publish_acp_options)
        self._unattended = unattended
        self._browsers = browsers
        self._device_browsers = device_browsers
        self._compaction = compaction
        self._input_prediction = input_prediction
        self._tool_executions = tool_executions
        self._store = store
        self._mcp_apps = mcp_apps
        self._restart = restart_coordinator
        self._threads = threads
        self._configurations = configurations
        self._compositions = compositions
        self._agent_reconstructor = agent_reconstructor
        self._environments = environment_service
        self._subagent_operator = subagent_operator
        self._subscription_sources = dict(subscription_sources or {})
        self._live_hub = live_hub
        self._summary_hub = summary_hub
        self._cleanup_timeout_seconds = cleanup_timeout_seconds
        self._thread_files = thread_files
        self._work = work
        self._bot_display_publisher: Callable[[DisplayPublication | None, bool, str | None], Awaitable[None]] | None = (
            None
        )
        self._root_capability_factory: Callable[[ResolvedRunComposition], AbstractCapability[AgentContext]] | None = (
            None
        )
        self.acp_schedule_catalog: (
            Callable[[ResolvedRunComposition, Thread], tuple[AbstractCapability[AgentContext], ...]] | None
        ) = None
        self.observe_thread_branch: Callable[[Thread], Awaitable[None]] | None = None
        self._pending_read_models: dict[
            str,
            tuple[Thread, ObjectRef, HarnessState, ObjectRef | None, Sequence[ModelMessage] | None],
        ] = {}
        self._read_model_tasks: dict[str, asyncio.Task[None]] = {}
        self._read_model_slots = CapacityLimiter(2)
        self._running_read_models: set[str] = set()

    @cached_property
    def _agents(self) -> AgentReconstructor:
        return self._agent_reconstructor()

    def replace_subscription_sources(self, sources: Mapping[str, SubscriptionSource]) -> None:
        """Apply account rediscovery to future Runs; existing resolvers retain their sources."""
        self._subscription_sources = dict(sources)

    def set_root_capability_factory(
        self,
        factory: Callable[[ResolvedRunComposition], AbstractCapability[AgentContext]],
    ) -> None:
        if self._root_capability_factory is not None:
            raise RuntimeError("Root Thread Capability factory is already configured")
        self._root_capability_factory = factory

    def set_bot_display_publisher(
        self, publisher: Callable[[DisplayPublication | None, bool, str | None], Awaitable[None]]
    ) -> None:
        self._bot_display_publisher = publisher

    def _publish_acp_options(self, thread_id: str | None) -> None:
        if self._summary_hub is not None:
            self._summary_hub.publish_nowait(kind="acp_options", thread_id=thread_id)

    async def _read_acp_state(self, thread_id: str) -> AcpSessionState | None:
        value = await self._store.threads.acp_state(thread_id)
        return AcpSessionState.model_validate_json(value) if value is not None else None

    async def _save_acp_state(self, thread_id: str, state: AcpSessionState) -> None:
        commands_changed, options_changed = await self._store.threads.save_acp_state(thread_id, state.model_dump_json())
        if commands_changed:
            self._publish_acp_commands(thread_id)
        if options_changed:
            self._publish_acp_options(thread_id)

    def _publish_acp_commands(self, thread_id: str) -> None:
        if self._summary_hub is not None:
            self._summary_hub.publish_nowait(kind="acp_commands", thread_id=thread_id)

    async def retire_idle_acp(self, thread_id: str, *, force: bool = False) -> bool:
        saved = await self._store.threads.idle_acp_state(thread_id)
        return saved is not None and await self.acp_sessions.retire_idle(
            thread_id, AcpSessionState.model_validate_json(saved), force=force
        )

    def _acp_turn(
        self,
        composition: ResolvedRunComposition,
        source: LoadedHarnessUiConfiguration,
        saved: AcpSessionState | None,
        *,
        goal: GoalCapability | None = None,
        inbound: InboundAcpScope | None = None,
        scheduled: bool = False,
        restart: GracefulRestart | None = None,
        resume_from_restart: bool = False,
    ) -> AcpTurn:
        from a13n_harness.acp import AcpRunBinding, AcpSessionSetup

        from a13n_harness_ui.acp_execution import AcpTurn
        from a13n_harness_ui.environment_paths import AcpLocalPaths

        node = composition.root
        assert isinstance(node, ResolvedAcpNode)
        thread_id = composition.thread_id
        if composition.environment_profile.profile_id != FULL_CONTROL_PROFILE_ID:
            raise RunCoordinationError(
                "Launching a local ACP executable requires the Full Control local mode.",
                code="acp_requires_native_environment",
            )
        workspaces = composition.project_roots
        thread_files = self._thread_files.directory(thread_id) if self._thread_files is not None else None
        if workspaces:
            cwd = workspaces[0]
        elif thread_files is not None:
            cwd = str(thread_files / "tmp")
        else:
            raise RunCoordinationError("ACP scratch requires Thread files.", code="thread_files_unavailable")
        devices = frozenset(item.selection.alias for item in composition.environment_bindings)
        projects = local_root_aliases(workspaces, reserved=devices)
        primary = projects[0] if projects else "thread-files"
        captured = {
            *projects,
            "thread-files",
            "configuration",
            "user-skills",
            "builtin-skills",
            "builtin-coordinator-skills",
            *(f"content-plugin-{index}" for index in range(1, len(composition.content_plugins) + 1)),
        }

        def bind_environment(context: AgentContext) -> AcpRunBinding:
            local = frozenset(
                mount.name
                for mount in context.environment.snapshot.mounts
                if mount.name in captured and mount.provider_type == FULL_CONTROL_PROFILE.provider_key
            )
            view = context.environment.select_mounts(local, default_mount=primary)
            return AcpRunBinding(environment=view, resolve_local_path=AcpLocalPaths(view.snapshot))

        digest = acp_session_digest(node, cwd, workspaces[1:], thread_files, composition.role, composition)
        if inbound is not None and (policy := inbound.policy_digest) is not None:
            digest = canonical_digest({"session": digest, "inbound": policy})
        return AcpTurn(
            scratch=not workspaces,
            inbound=inbound is not None,
            primary_alias=primary,
            device_aliases=devices,
            role=composition.role or "ordinary",
            scheduled=scheduled,
            sessions=self.acp_sessions,
            resource=node.resource,
            digest=digest,
            policy_digest=canonical_digest(
                {
                    "generation_digest": composition.generation_digest,
                    "connectors": [item.connector_id for item in composition.connectors],
                    "codeact": any(recipe.capability == "codeact" for recipe in node.capabilities),
                }
            ),
            setup=AcpSessionSetup(
                cwd=cwd,
                instructions=(
                    *node.global_guidance,
                    node.resource.instructions,
                    *((inbound.system,) if inbound is not None and inbound.system else ()),
                ),
                additional_directories=workspaces[1:],
            ),
            thread_files=thread_files,
            inputs=self._acp_inputs,
            interaction_timeout_seconds=source.document.tools.interaction_timeout_seconds,
            ask_user_question_mode=(
                composition.ask_user_question_mode
                if composition.coordinator_thread_id is None and composition.role != "worker"
                else None
            ),
            goal=goal,
            restart=restart,
            resume_from_restart=resume_from_restart,
            saved=saved,
            persist=partial(self._save_acp_state, thread_id),
            update_title=partial(self._set_acp_title, thread_id),
            update_commands=partial(self._publish_acp_commands, thread_id),
            mark_completion_uncertain=partial(self._store.tool_executions.mark_uncertain, thread_id),
            restore_completion_unoffered=partial(self._store.tool_executions.restore_unoffered, thread_id),
            bind_environment=bind_environment,
        )

    async def _set_acp_title(self, thread_id: str, title: str) -> None:
        if await self._store.threads.set_acp_title(thread_id, title[:512]) and self._summary_hub is not None:
            await self._summary_hub.publish(kind="thread", thread_id=thread_id)

    async def _capture_browser(self, composition: ResolvedRunComposition) -> tuple[str | None, str]:
        if (
            isinstance(composition.root, ResolvedAgentNode)
            and composition.root.source_kind == "app"
            and composition.root.base_agent_id is None
        ):
            return None, "This App uses the built-in conversation profile."
        if composition.environment_profile.profile_id != FULL_CONTROL_PROFILE_ID:
            return None, "Host browser requires this Run to use Full Control."
        if self._browsers is None:
            return None, "Host browser is unavailable."
        binding = await self._browsers.admit(composition.thread_id)
        return binding, "" if binding is not None else self._browsers.unavailable_reason()

    async def _capture_browsers(
        self, composition: ResolvedRunComposition, source: LoadedHarnessUiConfiguration
    ) -> BrowserRunCatalog:
        keys = composition.browser_bindings
        if not keys:
            return BrowserRunCatalog()
        host: HostBrowserBackend | None = None
        host_reason = ""
        devices = self._device_browsers
        catalog: list[BrowserBinding] = []
        unavailable: dict[str, str] = {}
        device_status_readers: dict[str, Callable[[], str]] = {}
        eligible = False
        restricted = composition.run_configuration.allowed_hosts is not None
        for key in keys:
            binding = None
            if restricted:
                reason = "Browser traffic cannot enforce this Run's restricted allowed_hosts."
            elif key == "host":
                identity, reason = await self._capture_browser(composition)
                browsers = self._browsers
                if identity is not None and browsers is not None:
                    host = browsers.backend(composition.thread_id, identity)
                    binding = BrowserBinding(
                        key, host, on_human_control=partial(browsers.handback.blocked, composition.thread_id)
                    )
            else:
                binding = devices.binding(key, composition.thread_id) if devices is not None else None
                status = devices.snapshot(key) if devices is not None else None
                reason = "offline" if status is not None and not status.online else "unavailable"
            if binding is None:
                unavailable[key] = reason
                if key == "host":
                    host_reason = reason
                binding = unavailable_browser_binding(key, reason)
            else:
                eligible = True
                if isinstance(binding.backend, DeviceBrowserBackend):
                    device_status_readers[key] = binding.backend.status
            catalog.append(binding)

        def device_status(key: str) -> str:
            if key in unavailable:
                return unavailable[key]
            return device_status_readers[key]()

        device_names = {key: device.name for key in keys if (device := source.devices.get(key)) is not None}
        return BrowserRunCatalog(
            tuple(catalog) if eligible else (),
            BrowserContextCapability(
                host, unavailable=host_reason, keys=keys, device_status=device_status, device_names=device_names
            ),
        )

    def _conversation_capabilities(
        self,
        composition: ResolvedRunComposition,
        browser_catalog: BrowserRunCatalog,
        *,
        local: bool = True,
        restartable: bool = True,
    ) -> tuple[AbstractCapability[AgentContext], ...]:
        thread_id = composition.thread_id
        if (
            isinstance(composition.root, ResolvedAgentNode)
            and composition.root.source_kind == "app"
            and composition.root.base_agent_id is None
        ):
            return ()
        capabilities: list[AbstractCapability[AgentContext]] = []
        if local and browser_catalog.context is not None:
            capabilities.append(browser_catalog.context)
        if browser_catalog.bindings:
            capabilities.append(BrowserUseCapability())
        if (
            local
            and restartable
            and self._restart is not None
            and self._restart.enabled
            and thread_id != BOT_THREAD_ID
            and composition.root.source_kind not in {"bot", "live", "acp_agent"}
        ):
            capabilities.append(RestartPauseCapability(self._restart, thread_id))
        if local and self._root_capability_factory is not None:
            capabilities.append(self._root_capability_factory(composition))
        return tuple(capabilities)

    def forget_side_prefix(self, thread_id: str) -> None:
        if entry := self._side_prefixes.pop(thread_id, None):
            self._side_prefix_bytes -= entry[1]

    def prune_side_prefixes(self) -> None:
        now = monotonic()
        for thread_id, (_, _, expires) in tuple(self._side_prefixes.items()):
            if expires <= now:
                self.forget_side_prefix(thread_id)

    def _side_prefix(self, thread_id: str) -> _WarmSidePrefix | None:
        entry = self._side_prefixes.get(thread_id)
        if entry is None:
            return None
        if entry[2] <= monotonic():
            self.forget_side_prefix(thread_id)
            return None
        self._side_prefixes.move_to_end(thread_id)
        return entry[0]

    def _remember_side_prefix(self, thread_id: str, warm: _WarmSidePrefix) -> None:
        snapshot = warm.snapshot
        if warm.resolver is not None and snapshot.model_id is not None and snapshot.model is not None:
            # Replay resolves a fresh model; cached history must not own the Run's transport.
            warm = replace(warm, snapshot=replace(snapshot, model=None))
        entry = self._side_prefixes.get(thread_id)
        self.forget_side_prefix(thread_id)
        self.prune_side_prefixes()
        size = entry[1] if entry is not None and entry[0].snapshot is warm.snapshot else _prefix_size(warm.snapshot)
        if size > _SIDE_PREFIX_BYTES:
            return
        while self._side_prefixes and (
            self._side_prefix_bytes + size > _SIDE_PREFIX_BYTES or len(self._side_prefixes) >= _SIDE_PREFIX_LIMIT
        ):
            self.forget_side_prefix(next(iter(self._side_prefixes)))
        self._side_prefixes[thread_id] = warm, size, monotonic() + _SIDE_PREFIX_TTL
        self._side_prefix_bytes += size

    async def side_runner_factory(
        self, thread: Thread, idle_acp_source: Callable[[], AbstractAsyncContextManager[bool]]
    ) -> Callable[[SideSession], Awaitable[SideRunner]]:
        if thread.configuration.agent_source.kind == "acp_agent":
            state, _, _, _, _, _, _ = await self._load_run_state(thread, include_display=False)
            history = state.message_history

            async def prepare_acp(_: SideSession) -> SideRunner:
                from acp import RequestError

                try:
                    return await self._prepare_acp_side(thread, history, idle_acp_source)
                except AcpError as exc:
                    raise ThreadError(str(exc), code=exc.code) from exc
                except RequestError as exc:
                    if exc.code == RequestError.auth_required().code:
                        raise ThreadError("Sign in to the external ACP Agent.", code="acp_auth_required") from exc
                    raise ThreadError(f"Could not open an ACP side session: {exc}", code="acp_side_failed") from exc
                except TimeoutError as exc:
                    raise ThreadError("Opening the ACP side session timed out.", code="acp_side_failed") from exc
                except OSError as exc:
                    raise ThreadError(f"Could not open an ACP side session: {exc}", code="acp_side_failed") from exc

            return prepare_acp

        warm = self._side_prefix(thread.thread_id)
        if warm is not None and warm.continuation_id == _continuation_id(thread):

            async def prepare_warm(side: SideSession) -> SideRunner:
                prefix = warm.snapshot
                if warm.resolver is not None and prefix.model_id is not None:
                    account = warm.account
                    model = None
                    if account is not None:
                        try:
                            model = await warm.resolver.resolve(
                                prefix.model_id,
                                thread_id=thread.thread_id,
                                prediction=True,
                                prediction_account=account.account_id,
                                notify_selection=False,
                            )
                        except ModelResolutionError as exc:
                            if exc.code != "subscription_group_unavailable":
                                raise
                    if model is None:
                        model = await warm.resolver.resolve(
                            prefix.model_id, thread_id=thread.thread_id, notify_selection=False
                        )
                    prefix = replace(prefix, model=model)
                return native_runner(side, prefix)

            return prepare_warm

        # Load while this head is still selected; a later turn may replace and prune it.
        state, deferred, reference, _, positions, _, _ = await self._load_run_state(thread, include_display=False)
        composition = await self._store.objects.read_model(reference, ResolvedRunComposition) if reference else None

        async def prepare_cold(side: SideSession) -> SideRunner:
            if deferred is not None:
                raise ThreadError(
                    "The saved request needs a tool result before it can be replayed.", code="side_prefix_pending"
                )
            try:
                prefix = await self._prepare_cold_side(thread, state, composition, positions)
            except (HarnessUiError, HarnessError) as exc:
                raise ThreadError(
                    f"Could not prepare the saved conversation for a side question: {exc}",
                    code="side_prefix_unavailable",
                ) from exc
            return native_runner(side, prefix, prepared_turn=True)

        return prepare_cold

    async def _selection(
        self, thread: Thread, source: LoadedHarnessUiConfiguration, *, owner_id: str | None = None
    ) -> ThreadCompositionSelection:
        configuration = thread.configuration
        owner = None
        if configuration.working_directory_mode == "coordinator":
            owner = (
                await self._store.threads.get(owner_id)
                if owner_id is not None
                else await self._threads.directory_owner(thread.thread_id)
            )
        effective = resolve_working_directories(
            configuration, source, owner=owner.configuration if owner is not None else None
        )
        return replace(
            ThreadCompositionSelection.from_thread(thread, configuration=effective),
            coordinator_configuration_version=owner.configuration.version if owner is not None else None,
        )

    async def _interactive_selection(
        self, thread: Thread, source: LoadedHarnessUiConfiguration
    ) -> ThreadCompositionSelection:
        owner = (await self._store.threads.worker_owners((thread.thread_id,))).get(thread.thread_id)
        return replace(
            await self._selection(thread, source, owner_id=owner),
            role="worker"
            if owner is not None
            else "coordinator"
            if await self._store.threads.is_coordinator(thread.thread_id)
            else "ordinary",
            coordinator_thread_id=owner,
        )

    async def _prepare_cold_side(
        self,
        thread: Thread,
        state: HarnessState,
        composition: ResolvedRunComposition | None,
        positions: dict[str, str | None],
    ) -> PrefixSnapshot:
        source = await self._required_configuration()
        selection = await self._interactive_selection(thread, source)
        if (
            composition is None
            or not isinstance(composition.root, ResolvedAgentNode)
            or composition.root.source_kind != "agent"
            or composition.root.source_id != thread.configuration.agent_source.id
            or composition.thread_configuration_version != thread.configuration.version
            or composition.coordinator_configuration_version != selection.coordinator_configuration_version
            or composition.role != selection.role
        ):
            composition = await self._compositions.resolve(source, selection)
        reconstructed = self._agents.reconstruct(
            composition,
            subagent_operator=self._subagent_operator,
            root_capabilities=self._conversation_capabilities(
                composition,
                BrowserRunCatalog(context=BrowserContextCapability(unavailable="Unavailable in side preparation.")),
                restartable=False,
            ),
            subscription_sources=self._subscription_sources,
            memory_positions=positions,
        )
        captured: PrefixSnapshot | None = None

        async def resolve(context, model_id: str):
            return await reconstructed.model_resolver.resolve(
                model_id, thread_id=context.deps.thread_id, notify_selection=False
            )

        marker = "Prepare the side question boundary."

        def observe(prefix: PrefixSnapshot) -> None:
            nonlocal captured
            # The real side request supplies its own user turn.
            tail = prefix.messages[-1]
            if not isinstance(tail, ModelRequest):
                return
            parts = [part for part in tail.parts if not isinstance(part, UserPromptPart) or part.content != marker]
            captured = replace(prefix, messages=(*prefix.messages[:-1], replace(tail, parts=parts)))
            raise _SideBoundaryReached("Side prefix prepared.", code="side_prefix_prepared")

        async with self._environments.side_preparation(composition) as environment:
            with TemporaryDirectory(prefix="a13n-side-context-") as data_root:
                bindings = production_run_bindings(
                    RunBindings(
                        instance=AgentInstanceContext(
                            identity=AgentIdentityRef(issuer="a13n-harness-ui", subject=thread.thread_id),
                            agent_instance_id=f"side-preparation-{uuid4().hex}",
                        ),
                        configuration=reconstructed.run_configuration,
                        environment=environment.runtime,
                        instruction_reference_root=environment.instruction_reference_root,
                        tool_result_directory=environment.tool_result_directory,
                        retained_history_directory=environment.retained_history_directory,
                        model_resolver=resolve,
                        prefix_observer=observe,
                        tool_execution=self._tool_executions.runtime if self._tool_executions is not None else None,
                        codeact_state=CodeActStateOwner(),
                        unattended=True,
                    ),
                    reconstructed.definition_capability_ids,
                    web=reconstructed.fresh_web_binding(),
                    data_root=Path(data_root),
                    thread_id=thread.thread_id,
                    object_store_policy=self._store.settings.object_store,
                )
                try:
                    async with reconstructed.executable.stream(
                        marker, bindings=bindings, previous_state=state
                    ) as stream:
                        async for _ in stream:
                            pass
                except _SideBoundaryReached:
                    pass
        if captured is None:
            raise ThreadError("The agent did not prepare a model request.", code="side_prefix_unavailable")
        return captured

    async def _prepare_acp_side(
        self,
        thread: Thread,
        history: Sequence[ModelMessage],
        idle_acp_source: Callable[[], AbstractAsyncContextManager[bool]],
    ) -> SideRunner:
        from acp import RequestError, schema

        from a13n_harness_ui.acp_execution import acp_session_covers_history, visible_conversation_context

        source = await self._required_configuration()
        composition = await self._compositions.resolve(source, await self._interactive_selection(thread, source))
        turn = self._acp_turn(composition, source, None)
        scope = acp_options_scope(turn.resource, turn.workspace)

        @asynccontextmanager
        async def connect():
            async with AsyncExitStack() as resources:
                setup = turn.setup
                if turn.scratch and not Path(setup.cwd).is_dir():
                    setup = replace(setup, cwd=resources.enter_context(TemporaryDirectory(prefix="a13n-acp-side-")))
                transport, availability = resolve_local_transport(turn.resource, setup.cwd)
                runtime = await open_local_acp(
                    resources, transport, availability, capabilities=schema.ClientCapabilities()
                )
                capabilities = runtime.capabilities.session_capabilities
                forked = False
                if setup == turn.setup and capabilities is not None and capabilities.fork is not None:
                    async with idle_acp_source() as idle:
                        current = await self._threads.side_source(thread.thread_id)
                        saved = await self._read_acp_state(thread.thread_id)
                        if (
                            idle
                            and _continuation_id(current) == _continuation_id(thread)
                            and current.configuration.version == thread.configuration.version
                            and saved is not None
                            and saved.digest == turn.digest
                            and saved.session_id
                            and acp_session_covers_history(saved, history)
                        ):
                            try:
                                async with acp_session_deadline():
                                    await runtime.fork_session(saved.session_id, setup)
                                forked = True
                            except RequestError as exc:
                                if exc.code not in {
                                    RequestError.method_not_found("session/fork").code,
                                    RequestError.resource_not_found().code,
                                }:
                                    raise
                else:
                    saved = await self._read_acp_state(thread.thread_id)

                owns_session = forked
                prior_context = ()
                try:
                    if not forked:
                        prior_context = visible_conversation_context(history)
                        options = dict(turn.resource.default_options)
                        if saved is not None and (saved.digest in {scope, turn.digest} or saved.options_scope == scope):
                            options.update(saved.options)
                        async with acp_session_deadline():
                            session_id = await runtime.open_session(setup)
                            if saved is not None and session_id == saved.session_id:
                                raise AcpError(
                                    "acp_side_invalid", "The ACP agent did not return a distinct side session."
                                )
                            owns_session = True
                            await restore_side_acp_options(runtime, options)
                    if not runtime.connected:
                        raise ConnectionError("The ACP side connection closed during setup.")
                    yield runtime, prior_context
                finally:
                    if owns_session:
                        with suppress(AcpError, RequestError, OSError, TimeoutError):
                            async with asyncio.timeout(3):
                                await runtime.close_session()

        return await acp_side_runner(connect())

    async def acp_configuration_scope(self, thread_id: str) -> str | None:
        thread = await self._threads.require_interactive(thread_id)
        if (
            thread.archived
            or thread.parent_thread_id is not None
            or thread.configuration.agent_source.kind != "acp_agent"
        ):
            return None
        source = await self._required_configuration()
        agent = source.acp_agents.get(thread.configuration.agent_source.id)
        if agent is None:
            return None
        try:
            configuration = await self._threads.effective_configuration(thread, generation=source)
            cwd = self._threads.acp_workspace(configuration)
        except ThreadError:
            return None
        return acp_options_scope(agent, cwd)

    async def acp_commands(self, thread_id: str, *, allow_saved: bool) -> tuple[AcpCommand, ...]:
        scope = await self.acp_configuration_scope(thread_id)
        if scope is None:
            return ()
        commands = self.acp_sessions.commands(thread_id, scope=scope)
        if commands is not None:
            return commands
        if not allow_saved:
            return ()
        saved = await self._read_acp_state(thread_id)
        if saved is None or not saved.commands:
            return ()
        thread = await self._threads.require_interactive(thread_id)
        if await saved_acp_selection_matches(self._store, self._thread_files, thread, saved, scope):
            return saved.commands
        return ()

    async def cached_inbound_acp_commands(self, thread_id: str, scope: InboundAcpScope) -> tuple[AcpCommand, ...]:
        prepared = await self._acp_option_turn(thread_id, scope)
        if prepared is None:
            return ()
        _, _, _, saved, turn = prepared
        if saved is None or saved.digest != turn.digest:
            return ()
        if self.acp_sessions.matches(thread_id, turn.digest, saved.session_id):
            commands = self.acp_sessions.commands(thread_id, scope=acp_options_scope(turn.resource, turn.workspace))
            if commands is not None:
                return commands
        return saved.commands

    async def _acp_option_turn(self, thread_id: str, inbound: InboundAcpScope | None):
        thread = await self._threads.require_interactive(thread_id)
        if thread.archived or thread.parent_thread_id is not None:
            return None
        if thread.configuration.agent_source.kind != "acp_agent":
            return None
        source = await self._required_configuration()
        selection = await self._interactive_selection(thread, source)
        if inbound is not None:
            selection = selection.with_environment(inbound.environment)
        composition = await self._compositions.resolve(source, selection)
        if not isinstance(composition.root, ResolvedAcpNode):
            return None
        saved = await self._read_acp_state(thread_id)
        turn = self._acp_turn(composition, source, saved, inbound=inbound)
        return thread, source, composition, saved, turn

    async def prepare_acp_options(
        self,
        thread_id: str,
        change: AcpOptionChange | None,
        *,
        inbound: InboundAcpScope | None = None,
        cached: bool = False,
    ) -> tuple[AcpOption, ...]:
        from acp import RequestError

        prepared = await self._acp_option_turn(thread_id, inbound)
        if prepared is None:
            return ()
        thread, source, composition, saved, turn = prepared
        if cached:
            if saved is not None and self.acp_sessions.matches(thread_id, turn.digest, saved.session_id):
                return self.acp_sessions.options(thread_id)
            return ()

        def healthy_options(state: AcpSessionState | None) -> tuple[AcpOption, ...] | None:
            if state is not None and self.acp_sessions.matches(thread_id, turn.digest, state.session_id):
                options = self.acp_sessions.options(thread_id)
                if not acp_model_needs_discovery(options, turn.resource.preset):
                    return options
            return None

        if change is None and inbound is None:
            # A catalog read does not hold the Thread fence or prepare its execution session.
            scope = acp_options_scope(turn.resource, turn.workspace)
            while True:
                if (live := healthy_options(saved)) is not None:
                    self.acp_sessions.touch(thread_id)
                    return live
                selection = saved
                if saved is not None and not (
                    saved.digest == turn.digest
                    or await saved_acp_selection_matches(self._store, self._thread_files, thread, saved, scope)
                ):
                    selection = None
                error = None
                try:
                    options = await self.acp_sessions.catalog_options(turn.resource, turn.workspace, selection)
                except HarnessUiError as exc:
                    error = exc
                    options = ()
                # A PUT can install a resident or commit newer values during preview discovery.
                current = await self._read_acp_state(thread_id)
                if (live := healthy_options(current)) is not None:
                    self.acp_sessions.touch(thread_id)
                    return live
                if current == saved:
                    if error is not None:
                        raise error
                    return options
                saved = current
        if healthy_options(saved) is None:
            # Reuse the ACP middleware for discovery only. There is no root
            # admission, prompt, live publication, or tool-call authority.
            turn.prewarm = True
            if turn.scratch and self._thread_files is not None:
                await self._thread_files.touch(thread_id)
            skills_recipe = next((item for item in composition.root.capabilities if item.capability == "skills"), None)
            preparation = (
                self._environments.side_preparation(composition)
                if skills_recipe is not None or turn.device_aliases
                else nullcontext(None)
            )
            async with preparation as plan:
                if skills_recipe is not None and plan is not None:
                    turn.skill_manager = create_skill_manager(
                        skills_recipe.configuration,
                        path_layout=plan.path_layout,
                        include_coordinator_skills=composition.role == "coordinator",
                    )
                state, _, _, _, positions, _, _ = await self._load_run_state(thread)
                browser_catalog = await self._capture_browsers(composition, source)
                reconstructed = self._agents.reconstruct(
                    composition,
                    subagent_operator=None,
                    acp_turn=turn,
                    root_capabilities=(
                        *self._conversation_capabilities(composition, browser_catalog),
                        *(inbound.capabilities() if inbound is not None else ()),
                        # Discovery only. The prompt's own admission supplies execution authority.
                        *(
                            self.acp_schedule_catalog(composition, thread)
                            if self.acp_schedule_catalog is not None
                            else ()
                        ),
                    ),
                    subscription_sources=self._subscription_sources,
                    memory_positions=positions,
                )
                bindings = RunBindings(
                    instance=AgentInstanceContext(
                        identity=AgentIdentityRef(issuer="a13n-harness-ui", subject=thread_id),
                        agent_instance_id=f"agent-{uuid4().hex[:20]}",
                        actor="a13n-harness-ui.root",
                        host_refs={"thread_id": thread_id},
                    ),
                    environment=plan.runtime if plan is not None else None,
                    browser_bindings=browser_catalog.bindings,
                    configuration=reconstructed.run_configuration,
                    model_resolver=reconstructed.model_resolver,
                    unattended=self._unattended,
                    tool_execution=self._tool_executions.runtime if self._tool_executions is not None else None,
                    codeact_state=self._tool_executions.state(thread_id) if self._tool_executions is not None else None,
                )
                try:
                    async with reconstructed.executable.stream(bindings=bindings, previous_state=state) as stream:
                        async for _ in stream:
                            pass
                except AcpError as exc:
                    raise ThreadError(str(exc), code=exc.code) from exc
                except (RequestError, ConnectionError, TimeoutError) as exc:
                    raise ThreadError(
                        "Could not open the external ACP session.", code="acp_session_unavailable"
                    ) from exc
        if change is None:
            return self.acp_sessions.options(thread_id)
        previous_option = next((item for item in self.acp_sessions.options(thread_id) if item.id == change.id), None)
        options, unrestored = await self.acp_sessions.set_option(thread_id, change)
        current = await self._read_acp_state(thread_id)
        assert current is not None
        values = {option.id: option.value for option in options}
        values.update((key, value) for key, value in current.options.items() if key in unrestored)
        labels = acp_option_labels(options)
        for key in unrestored:
            labels.pop(key, None)
            if key in current.option_labels:
                labels[key] = current.option_labels[key]
        display_option_ids = acp_display_option_ids(options)
        for role, saved_key in current.display_option_ids.items():
            if saved_key in unrestored:
                display_option_ids[role] = saved_key
        update: dict[str, Any] = {
            "options": values,
            "option_labels": labels,
            "display_option_ids": display_option_ids,
            "explicit_options": frozenset(
                key for key in values if not current.prompted and (key == change.id or key in current.explicit_options)
            ),
        }
        live_known, live_window = self.acp_sessions.live_context_window(thread_id)
        if live_known:
            update["context_window"] = live_window
        elif previous_option is not None and previous_option.is_model and change.value != previous_option.value:
            update["context_window"] = None
        with CancelScope(shield=True):
            await self._save_acp_state(thread_id, current.model_copy(update=update))
        return options

    async def capture(
        self,
        *,
        thread_id: str,
        prompt: RunInputValue | None = None,
        response: ThreadDeferredResponse | None = None,
        restart: RestartItem | None = None,
        mutation: ThreadConfigurationMutation | None = None,
        model_overrides: RunModelOverrides | None = None,
        environment: EnvironmentSelectionPatch | None = None,
        organization: MemoryOrganizationRun | None = None,
        ingress: AppIngress | None = None,
        rewind: MessageRewind | None = None,
        compact_instruction: str | None = None,
    ) -> RootRunAdmission:
        """Resolve admission using detached store reads; never connect to a Device."""
        if sum(value is not None for value in (prompt, response, restart, compact_instruction)) != 1:
            raise RunCoordinationError(
                "A root operation requires one prompt, deferred response, planned continuation, or compaction.",
                code="run_input_invalid",
            )
        prompt = None if prompt is None else detach_input(prompt)
        response = None if response is None else response.model_copy(deep=True)
        thread = rewind.thread if rewind is not None else await self._threads.get(thread_id)
        if thread.parent_thread_id is not None:
            raise ThreadError("Only root Threads can start a root operation.", code="child_thread_scoped")
        if thread.archived:
            raise ThreadError("An archived Thread cannot run.", code="thread_archived")
        if thread.memory_scope is not None:
            if organization is None or thread.memory_scope != organization.scope.key or prompt is None:
                raise ThreadError("Memory Threads are observation-only.", code="memory_thread_read_only")
            source = organization.source
            published = await self._compositions.publish_memory(source, thread)
            memory_state, _, _, _, _, archive, _ = await self._load_run_state(thread)

            def prepare_memory_history() -> HarnessState:
                saved = archive.tail if archive is not None else saved_display_history(memory_state)
                display = DisplayHistoryCollector(memory_state.message_history, saved).capture()
                return with_display_history(HarnessState.new(thread_id=thread_id), display)

            fresh = await to_thread.run_sync(prepare_memory_history)
            return RootRunAdmission(
                thread, source, published, fresh, None, prompt, None, organization=organization, display=archive
            )
        if organization is not None:
            raise ThreadError("Organization requires a Memory Thread.", code="memory_thread_required")
        if mutation is not None:
            thread = await self._threads.update_configuration(thread_id=thread_id, mutation=mutation)
        if restart is not None and (thread.continuation != restart.checkpoint or thread_id != restart.thread_id):
            raise RunCoordinationError("The saved restart continuation changed.", code="restart_conflict")
        if restart is not None and restart.cause == "process_loss":
            execution = thread.last_execution
            if execution is None or execution.status != "running" or execution.run_id != restart.run_id:
                raise RunCoordinationError("The interrupted execution is no longer selected.", code="restart_conflict")
        if rewind is None:
            (
                previous_state,
                deferred,
                previous_composition,
                accepted,
                positions,
                archive,
                interactive_schedules,
            ) = await self._load_run_state(thread)
        else:
            previous_state, previous_composition = rewind.state, rewind.prior_composition
            deferred, accepted, positions, archive, interactive_schedules = None, None, {}, rewind.display, False
        if restart is not None and previous_composition != restart.composition:
            raise RunCoordinationError("The saved restart composition changed.", code="restart_conflict")
        if compact_instruction is not None and thread.continuation is None:
            raise ThreadError("There is no saved history to compact.", code="compaction_history_missing")
        if (self._unattended or compact_instruction is not None) and (deferred is not None or accepted is not None):
            raise RunCoordinationError(
                "The Thread has an unfinished deferred decision; resolve it in an interactive surface.",
                code="thread_deferred_pending",
            )
        if prompt is not None and deferred is not None:
            assert thread.continuation is not None
            response = ThreadDeferredResponse(
                expected_continuation_id=thread.continuation.logical_digest,
                responses=(),
            )
        deferred_resume = _deferred_resume(thread=thread, requests=deferred, response=response)
        if deferred_resume is None and accepted is not None:
            deferred_resume = accepted.recover()
        owner = (await self._store.threads.worker_owners((thread_id,))).get(thread_id)
        role = (
            "worker"
            if owner is not None
            else "coordinator"
            if await self._store.threads.is_coordinator(thread_id)
            else "ordinary"
        )
        previous = (
            None
            if previous_composition is None
            else await self._store.objects.read_model(previous_composition, ResolvedRunComposition)
        )
        last_execution = thread.last_execution
        if (
            ingress in {"guest_prompt", "app"}
            and deferred_resume is not None
            and (
                interactive_schedules
                or (
                    last_execution is not None
                    and last_execution.schedule_origin is not None
                    and last_execution.status in {"suspended", "running"}
                )
            )
        ):
            raise RunCoordinationError(
                "The owner must resolve the pending Schedule decision.", code="thread_deferred_pending"
            )
        if (
            ingress == "guest_prompt"
            and deferred_resume is not None
            and previous is not None
            and previous.app_ingress != "guest_prompt"
            and isinstance(previous.root, ResolvedAgentNode)
            and any(recipe.app_id is not None for recipe in previous.root.harness_plugins)
        ):
            raise RunCoordinationError(
                "The owner must resolve the pending Thread decision before a guest can submit.",
                code="thread_deferred_pending",
            )
        retained_app = thread.app_id is not None and deferred_resume is not None and previous is not None
        if retained_app and restart is None and previous is not None and previous_composition is not None:
            source = await self._configurations.load(previous.generation_digest)
            published = PublishedRunComposition(value=previous, reference=previous_composition)
        elif restart is None:
            source = await self._required_configuration()
            patched = frozenset() if mutation is None else mutation.patch.deferred_override_fields()
            # Retain each captured directory axis unless response admission overrides it.
            captured_environment = previous if response is not None else None
            if captured_environment is not None and not patched & DIRECTORY_FIELDS:
                selection = replace(
                    ThreadCompositionSelection.from_thread(thread),
                    coordinator_configuration_version=captured_environment.coordinator_configuration_version,
                )
            else:
                selection = await self._selection(thread, source, owner_id=owner)
            selection = replace(selection, role=role, coordinator_thread_id=owner).with_environment(
                environment, captured=captured_environment, patched=patched
            )
            published = await self._compositions.publish(
                source,
                selection,
                model_overrides=model_overrides,
                ingress=ingress,
                deferred_capture=previous if deferred_resume is not None else None,
            )
        else:
            captured = await self._store.objects.read_model(restart.composition, ResolvedRunComposition)
            source = await self._configurations.load(captured.generation_digest)
            # Restart retains the captured dependencies, but coordination belongs to the
            # durable Thread, just as in ordinary/deferred admission.
            captured = captured.model_copy(update={"role": role, "coordinator_thread_id": owner})
            envelope = await self._store.objects.publish_model(object_kind=ObjectKind.run_composition, value=captured)
            published = PublishedRunComposition(value=captured, reference=envelope.ref)
        if (retained_app or restart is not None) and published.value.bot_notes_enabled:
            # Resuming captured dependencies does not restore revoked Bot Note access.
            current = await self._configurations.current()
            if current is None or not current.document.webui.bot.enabled:
                published = await self._compositions.save(
                    published.value.model_copy(update={"bot_notes_enabled": False})
                )
        if restart is not None:
            await self._environments.validate_admission(published.value)
            previous_state = await self._store.usage.restore(thread_id=thread_id, state=previous_state)
        elif retained_app:
            await self._environments.validate_admission(published.value)
        else:
            captured = await self._environments.admit(published.value)
            browser_id = (
                previous.origin_browser_id if response is not None and previous is not None else origin_browser.get()
            )
            if browser_id is not None:
                captured = captured.model_copy(update={"origin_browser_id": browser_id})
            if captured != published.value:
                envelope = await self._store.objects.publish_model(
                    object_kind=ObjectKind.run_composition, value=captured
                )
                published = PublishedRunComposition(value=captured, reference=envelope.ref)
        if previous is not None and isinstance(previous.root, ResolvedAcpNode) != isinstance(
            published.value.root, ResolvedAcpNode
        ):
            # Native and ACP retain different prompt histories. Do not use one
            # conversation's cursor or observed versions to authorize the other's writes.
            positions = {}
            previous_state = clear_file_memory_observations(previous_state)
        if compact_instruction is not None and isinstance(published.value.root, ResolvedAcpNode):
            raise ThreadError("This context is owned by the external ACP Agent.", code="compaction_peer_owned")
        browser_catalog = await self._capture_browsers(published.value, source)
        return RootRunAdmission(
            thread,
            source,
            published,
            previous_state,
            deferred_resume,
            prompt,
            response,
            positions,
            resume_usage=restart is not None and UsageSnapshot.from_state(previous_state) is not None,
            resume_from_restart=restart is not None,
            interactive_schedules=interactive_schedules,
            compact_instruction=compact_instruction,
            display=archive,
            browser_catalog=browser_catalog,
            external_context=await self._store.threads.external_context(thread_id),
            acp_state=(rewind.acp_state if rewind is not None else await self._read_acp_state(thread_id))
            if isinstance(published.value.root, ResolvedAcpNode)
            else None,
        )

    async def is_selected_waiting_goal(self, thread_id: str, digest: str) -> bool:
        thread = await self._threads.get(thread_id)
        return (
            not thread.archived
            and thread.continuation is not None
            and thread.continuation.logical_digest == digest
            and thread.read_model is not None
            and thread.read_model.goal is not None
            and thread.read_model.goal.status == "waiting"
        )

    async def admit_pending_prompt(
        self, thread: Thread, execution: ThreadExecution, prompt: SubmittedPrompt, *, retry_of: str | None
    ) -> None:
        await self._store.threads.admit_pending_prompt(
            thread.thread_id, execution, prompt, context_id=_continuation_id(thread), retry_of=retry_of
        )

    async def execute(
        self,
        admission: RootRunAdmission,
        *,
        on_stream: Callable[[HarnessRunStream[Any], RootInputFiles | None, AcpTurn | None], Awaitable[None]]
        | None = None,
        goal: GoalView | None = None,
        on_goal: Callable[[GoalView], Awaitable[None]] | None = None,
        on_goal_ready: Callable[[GoalCapability], None] | None = None,
        should_wait_for_workers: Callable[[], Awaitable[bool]] | None = None,
        on_main_account: Callable[[MainAccountSelection], Awaitable[None]] | None = None,
        on_skill_catalog: Callable[[BoundSkillCatalog], None] | None = None,
        on_checkpoint: Callable[[RootContinuationSelection], None] | None = None,
    ) -> RootRunOutcome:
        thread_id = admission.thread.thread_id
        completions = (
            self._tool_executions.prompt_inputs(thread_id)
            if self._tool_executions is not None and admission.inbound_acp is not None and admission.prompt is not None
            else nullcontext(((), None))
        )
        async with (
            self._compaction.use(thread_id) if self._compaction is not None else nullcontext(),
            completions as (items, acknowledge_child),
        ):
            if items and admission.prompt is not None:
                user_parts = (admission.prompt,) if isinstance(admission.prompt, str) else admission.prompt
                admission = replace(admission, prompt=(*user_parts, *items))
            outcome = await self._execute(
                admission,
                on_stream=on_stream,
                goal=goal,
                on_goal=on_goal,
                on_goal_ready=on_goal_ready,
                should_wait_for_workers=should_wait_for_workers,
                on_main_account=on_main_account,
                on_skill_catalog=on_skill_catalog,
                on_checkpoint=on_checkpoint,
            )
            if (
                acknowledge_child is not None
                and outcome.continuation.status == "selected"
                and outcome.result.state is not None
            ):
                acknowledge_child(outcome.result.state)
            return outcome

    async def _execute(
        self,
        admission: RootRunAdmission,
        *,
        on_stream: Callable[[HarnessRunStream[Any], RootInputFiles | None, AcpTurn | None], Awaitable[None]]
        | None = None,
        goal: GoalView | None = None,
        on_goal: Callable[[GoalView], Awaitable[None]] | None = None,
        on_goal_ready: Callable[[GoalCapability], None] | None = None,
        should_wait_for_workers: Callable[[], Awaitable[bool]] | None = None,
        on_main_account: Callable[[MainAccountSelection], Awaitable[None]] | None = None,
        on_skill_catalog: Callable[[BoundSkillCatalog], None] | None = None,
        on_checkpoint: Callable[[RootContinuationSelection], None] | None = None,
    ) -> RootRunOutcome:
        thread = admission.thread
        thread_id = thread.thread_id
        run_checkpoint: ObjectRef | None = None
        checkpoint_error: Exception | None = None
        pending = admission.pending_prompt
        prompt_selected = False

        def can_save_excerpt(selection: _PromptSelection) -> bool:
            return admission.compact_instruction is None and (
                pending is None or prompt_selected or selection.get("input_committed", False)
            )

        source, published = admission.source, admission.published
        previous_state, deferred_resume = admission.previous_state, admission.deferred_resume
        prompt = admission.prompt
        with phase("prepare") as preparation_span:
            record_span_metadata(
                preparation_span,
                {"prepare.input_kind": "deferred_response" if admission.response is not None else "prompt"},
            )

            previous_state, legacy_display = await to_thread.run_sync(detach_display_history, previous_state)
            archive = admission.display
            if archive is None and legacy_display is not None:
                archive = DisplayArchive(tail=legacy_display)
            if archive is not None:
                archive = await prepare_display(self._store.objects, archive)

            def prepare_history() -> tuple[HarnessState, GoalView | None, DisplayHistoryCollector]:
                # Deferred/planned continuation restores its checkpoint state. For a prompt,
                # admission already chose a new Goal, a live waiting Goal, or no Goal.
                selected_goal = saved_goal(previous_state) if admission.prompt is None else goal
                saved_tail = archive.tail if archive is not None else None
                history_for_display = (
                    previous_state.message_history
                    if saved_tail is None or saved_tail.pending_response is not None
                    else ()
                )
                display = DisplayHistoryCollector(
                    history_for_display, saved_tail, schedule_origin=admission.schedule_origin
                )
                # The collector owns inspection history during execution. Native
                # snapshots need not repeatedly decode and serialize that history;
                # _select_state reattaches it at every durable root boundary.
                state = with_goal(previous_state, selected_goal)
                return state, selected_goal, display

            # These detached snapshots can be large. Join preparation before any
            # stream or Capability hook can access the collector, even on cancellation.
            prior_state = previous_state
            previous_state, goal, display = await to_thread.run_sync(prepare_history)
            initial_goal = False
            goal_files = self._thread_files if admission.organization is None else None
            if goal is not None and goal.active:
                prior_goal = await to_thread.run_sync(saved_goal, prior_state)
                initial_goal = admission.prompt is not None and (
                    prior_goal is None or goal.goal_id != prior_goal.goal_id
                )
                if goal_files is not None:
                    progress = goal if isinstance(goal, GoalState) else GoalState.model_validate(goal.model_dump())
                    goal = await project_goal(progress, goal_files, thread_id)
                    previous_state = await to_thread.run_sync(with_goal, previous_state, goal)
            goal_capability = GoalCapability(
                goal,
                changed=on_goal,
                should_wait_for_workers=should_wait_for_workers,
                initial_input=initial_goal,
                files=goal_files,
                thread_id=thread_id,
            )
            if on_goal_ready is not None:
                on_goal_ready(goal_capability)
            base_continuation_id = thread.continuation.logical_digest if thread.continuation is not None else None

            strict_inputs = admission.strict_inputs

            def terminal_state(state: HarnessState) -> HarnessState:
                return state if strict_inputs is None else strict_inputs.prepare_cut(state)[0]

            async def save_checkpoint(
                state: HarnessState, live_messages: Sequence[ModelMessage] | None = None
            ) -> tuple[str, str]:
                nonlocal thread, run_checkpoint, checkpoint_error, prompt_selected
                assert stream is not None
                steers: tuple[str, ...] = ()
                exported_state = state
                # The export may replace in-memory binary data with stored references.
                raw_history = state.message_history_json
                if not isinstance(raw_history, bytes) or b'"a13n.stored"' in raw_history:
                    live_messages = None
                if strict_inputs is not None:
                    state, steers = strict_inputs.prepare_cut(state, primary=True, messages=live_messages)

                def resolve_checkpoint_history() -> tuple[Sequence[ModelMessage], tuple[str, ...]]:
                    decoded: Sequence[ModelMessage] = (
                        live_messages
                        if live_messages is not None and state is exported_state
                        else state.message_history
                    )
                    raw = state.message_history_json
                    completions = (
                        ()
                        if isinstance(raw, bytes) and b"tool_execution.completion" not in raw
                        else completion_ids(decoded)
                    )
                    return decoded, completions

                history, completions = await to_thread.run_sync(resolve_checkpoint_history)
                frozen = display.capture(history)
                selection = _prompt_selection(pending, display, frozen, may_have_dispatched=True)
                excerpt = (
                    await to_thread.run_sync(checkpoint_excerpt, thread.excerpt, history)
                    if can_save_excerpt(selection)
                    else thread.excerpt
                )
                # RootCheckpointCapability joins this operation and its marker
                # before propagating either native or AnyIO cancellation.
                previous_checkpoint = run_checkpoint
                advances_restart = self._restart is not None and admission.restart_eligible and acp_turn is None
                selected = await self._select_state(
                    thread=thread,
                    superseded=None if advances_restart else previous_checkpoint,
                    composition=published.reference,
                    memory_positions=reconstructed.memory_cursors.snapshot(),
                    interactive_schedules=admission.interactive_schedules,
                    accepted=stream.pending_deferred_input,
                    state=state,
                    display=frozen,
                    display_base=archive,
                    excerpt=excerpt,
                    activity_changed=excerpt != thread.excerpt,
                    tool_completions=completions,
                    messages=None,
                    terminal=False,
                    **selection,
                )
                if on_checkpoint is not None:
                    on_checkpoint(selected)
                if selected.status != "selected" or selected.reference is None:
                    assert selected.error is not None
                    checkpoint_error = selected.error
                    raise selected.error
                prompt_selected |= selection.get("input_committed", False)
                run_checkpoint = selected.reference
                thread = thread.model_copy(update={"continuation": selected.reference, "excerpt": excerpt})
                if strict_inputs is not None:
                    strict_inputs.commit(state, steers, messages=history)
                del history
                if self._restart is not None and advances_restart:
                    await self._restart.boundary(
                        RestartItem(
                            thread_id=thread_id,
                            root_thread_id=thread_id,
                            run_id=stream.run_id,
                            cause="process_loss",
                            composition=published.reference,
                            checkpoint=selected.reference,
                        )
                    )
                    if previous_checkpoint is not None and previous_checkpoint != selected.reference:
                        async with checkpoint_lock(self._store.layout.root, thread_id):
                            await self._remove_run_checkpoint(thread_id, previous_checkpoint)
                if self._summary_hub is not None:
                    await self._summary_hub.publish(kind="thread", thread_id=thread_id)
                return selected.reference.logical_digest, str(frozen.position)

            async def retain_tool_presentation(ctx: RunContext[AgentContext], event: AgentStreamEvent) -> None:
                if not isinstance(event, FunctionToolResultEvent):
                    return
                assert stream is not None
                observed = HarnessEvent(
                    thread_id=thread_id,
                    run_id=stream.run_id,
                    sequence=0,
                    occurred_at=datetime.now(UTC),
                    event=event,
                )
                image_events = await tool_images.observe(observed)
                app_events = (
                    await self._mcp_apps.observe(
                        observed, thread_id=thread_id, run_id=stream.run_id, context=stream.context
                    )
                    if self._mcp_apps is not None
                    else ()
                )
                locations = (
                    await tool_evidence.locations(
                        event, ctx.tools.get(event.part.tool_name), ctx.deps.environment.snapshot
                    )
                    if event.part.tool_name
                    else ()
                )
                display.supplement((*image_events, *app_events, *locations))

            run_composition = published.value
            if admission.schedule_origin is not None and run_composition.ask_user_question_mode == "async":
                # A detached answer would launch a separate turn with no claim to this Occurrence.
                run_composition = run_composition.model_copy(update={"ask_user_question_mode": "sync"})
            node = run_composition.root
            is_bot = thread_id == BOT_THREAD_ID
            acp_turn = (
                self._acp_turn(
                    run_composition,
                    source,
                    admission.acp_state,
                    goal=goal_capability,
                    inbound=admission.inbound_acp,
                    scheduled=admission.schedule_origin is not None,
                    restart=self._restart
                    if admission.restart_eligible and self._restart is not None and self._restart.enabled
                    else None,
                    resume_from_restart=admission.resume_from_restart,
                )
                if isinstance(node, ResolvedAcpNode)
                else None
            )
            if acp_turn is not None and admission.pending_prompt is not None:
                acp_turn.pending_prompt_dispatch = partial(
                    self._store.threads.set_pending_prompt_dispatch, thread_id, admission.pending_prompt.execution_id
                )

            def terminal_input(
                frozen: DisplayHistory | None, model_input: _InputCommitment
            ) -> tuple[DisplayHistory | None, _PromptSelection]:
                # Live input may precede the Native request or an ACP peer's confirmation.
                if pending is not None and frozen is not None and model_input != "complete":
                    frozen = display.without_uncommitted_input(frozen, pending.payload.source_id)
                return frozen, _prompt_selection(pending, display, frozen, may_have_dispatched=model_input != "absent")

            def native_terminal_input(history: Sequence[ModelMessage]) -> _InputCommitment:
                if run_checkpoint is not None:
                    return "complete"
                if pending is None or stream is None:
                    return "absent"
                return _native_input_commitment(history, pending.payload, stream.run_id)

            async def terminal_metadata(
                state: HarnessState, *, acp_retained: bool
            ) -> tuple[Sequence[ModelMessage], tuple[str, ...], _InputCommitment]:
                raw = state.message_history_json
                needs_history = not (isinstance(raw, bytes) and b'"suspended"' not in raw)
                needs_completions = not (isinstance(raw, bytes) and b"tool_execution.completion" not in raw)
                inspect_native_input = (
                    acp_turn is None
                    and run_checkpoint is None
                    and pending is not None
                    and stream is not None
                    and (not isinstance(raw, bytes) or pending.payload.source_id.encode() in raw)
                )

                def decode() -> tuple[Sequence[ModelMessage], tuple[str, ...], _InputCommitment]:
                    history = (
                        state.message_history if needs_history or needs_completions or inspect_native_input else ()
                    )
                    retained = (
                        ("complete" if acp_retained else "absent")
                        if acp_turn is not None
                        else native_terminal_input(history)
                    )
                    return (
                        history if needs_history else (),
                        completion_ids(history) if needs_completions else (),
                        retained,
                    )

                if needs_history or needs_completions or inspect_native_input:
                    return await to_thread.run_sync(decode)
                return decode()

            prediction = None
            if (
                self._input_prediction is not None
                and node.source_kind in ("agent", "acp_agent")
                and admission.organization is None
                and thread_supports_prediction(
                    source.document.input_prediction,
                    thread,
                    kind=node.source_kind,
                    worker=published.value.role == "worker" or published.value.coordinator_thread_id is not None,
                )
            ):
                prediction = replace(self._input_prediction, source_kind=node.source_kind)
            environment = None
            if is_bot and admission.organization is None:
                # Only Bot needs its runtime while constructing lazy target tools.
                preparation_span.set_attribute("a13n.phase.step", "environment")
                environment = await self._environments.prepare(published.value)
            preparation_span.set_attribute("a13n.phase.step", "reconstruction")
            pricing_catalog = await to_thread.run_sync(get_current_pricing_catalog)
            reconstruct = self._agents.reconstruct
            if prediction is not None:
                reconstruct = partial(reconstruct, root_plugins=(prediction,))
            if acp_turn is not None:
                reconstruct = partial(reconstruct, acp_turn=acp_turn)
            side_eligible = (
                acp_turn is None
                and admission.organization is None
                and side_parent_supported(thread)
                and not thread.archived
                and thread.configuration.agent_source.kind == "agent"
            )
            side_account: MainAccountSelection | None = None
            side_run_id: str | None = None

            async def observe_account(account: MainAccountSelection) -> None:
                nonlocal side_account
                side_account = account
                if warm := self._side_prefix(thread_id):
                    if warm.snapshot.run_id == side_run_id:
                        self._remember_side_prefix(thread_id, replace(warm, account=account))
                if on_main_account is not None:
                    await on_main_account(account)

            reconstructed = reconstruct(
                run_composition,
                background_compaction=self._compaction,
                pricing_catalog=pricing_catalog,
                memory_positions=admission.memory_positions,
                organization=admission.organization,
                subagent_operator=self._subagent_operator,
                unattended=self._unattended,
                resume_legacy_question=deferred_resume is not None
                and any(
                    item.target_call.tool_name == "ask_user_question"
                    or item.target_call.tool_name.endswith("__ask_user_question")
                    for item in deferred_resume.requests.calls
                ),
                root_capabilities=(
                    *(
                        (
                            MainAccountCapability(
                                node.model.model_id, observe_account if side_eligible else on_main_account
                            ),
                        )
                        if node.model is not None
                        else ()
                    ),
                    *(
                        (
                            BotEnvironmentsCapability(
                                service=self._environments, composition=published.value, runtime=environment.runtime
                            ),
                        )
                        if is_bot and environment is not None
                        else ()
                    ),
                    *((goal_capability,) if acp_turn is None else ()),
                    *admission.run_capabilities,
                    RootCheckpointCapability(
                        save_checkpoint,
                        before_response=partial(self._restart.invalidate, thread_id)
                        if self._restart is not None
                        else None,
                        pass_messages=True,
                    ),
                    _ToolPresentationCapability(retain_tool_presentation),
                    *self._conversation_capabilities(
                        published.value,
                        admission.browser_catalog,
                        local=admission.organization is None,
                    ),
                ),
                subscription_sources=self._subscription_sources,
            )
            record_configuration(published.value, reconstructed.definition_capability_ids)
            acp_skills_recipe = (
                next((item for item in published.value.root.capabilities if item.capability == "skills"), None)
                if acp_turn is not None
                else None
            )
            if (
                on_skill_catalog is not None
                and SkillsCapability.id not in reconstructed.definition_capability_ids
                and acp_skills_recipe is None
            ):
                on_skill_catalog(BoundSkillCatalog(items=()))
            input_files = (
                RootInputFiles(
                    self._thread_files,
                    thread_id,
                    source.document.input,
                    view_enabled=acp_turn is not None
                    or (
                        (published.value.root.tools is None or "view" in published.value.root.tools)
                        and any(
                            isinstance(capability, DynamicEnvironmentCapability)
                            and capability.configuration.files_enabled
                            for capability in reconstructed.executable.definition.capabilities
                        )
                    ),
                )
                if self._thread_files is not None and admission.organization is None
                else None
            )
            goal_capability.view_enabled = input_files is not None and input_files.view_enabled
            goal_capability.acp_reads_host_files = acp_turn is not None and acp_turn.thread_files is not None
            input_factory: RunInputFactory | None = None
            if prompt is not None and input_files is not None:
                submitted = prompt

                async def prepare_input(context: RunPreparationContext) -> RunInputValue:
                    assert input_files is not None
                    goal_path = None
                    if initial_goal and goal is not None:
                        await goal_capability.configure_file_access(context.environment)
                        goal_path = goal_capability.readable_path(goal)
                    return await input_files.prepare(submitted, context.environment, goal_path=goal_path)

                input_factory = prepare_input
                prompt = None
            if not is_bot:
                preparation_span.set_attribute("a13n.phase.step", "environment")
                live_without_files = published.value.root.source_kind == "live" and not any(
                    item.capability == "dynamic_environment" and item.configuration.get("files_enabled")
                    for item in published.value.root.capabilities
                )
                environment = (
                    None
                    if admission.organization is not None or live_without_files
                    else await self._environments.prepare(published.value)
                )
                if environment is not None and self.observe_thread_branch is not None:
                    await self.observe_thread_branch(thread)
            if acp_turn is not None and acp_skills_recipe is not None:
                if environment is not None:
                    acp_turn.skill_manager = create_skill_manager(
                        acp_skills_recipe.configuration,
                        path_layout=environment.path_layout,
                        include_coordinator_skills=published.value.role == "coordinator",
                    )
                    acp_turn.on_skill_catalog = on_skill_catalog
                elif on_skill_catalog is not None:
                    on_skill_catalog(BoundSkillCatalog(items=()))
            instance = AgentInstanceContext(
                identity=AgentIdentityRef(issuer="a13n-harness-ui", subject=thread.thread_id),
                agent_instance_id=f"agent-{uuid4().hex[:20]}",
                actor="a13n-harness-ui.root",
                host_refs={"thread_id": thread.thread_id},
            )
            usage_reporter = self._store.usage.reporter(thread_id, reconstructed.model_resolver.configured_models)
            model_call_check = (
                await reconstructed.compaction.prepare(
                    instance=instance,
                    reporter=usage_reporter,
                    state=previous_state,
                    limits=reconstructed.executable.definition_usage_limits(),
                    resume_usage=admission.resume_usage,
                )
                if reconstructed.compaction is not None
                else None
            )
            compaction_result = (
                await self._compaction.restore(previous_state)
                if self._compaction is not None and acp_turn is None
                else None
            )

            def observe_production(item: HarnessEvent) -> None:
                # The root's exact stream exists before Capability freezing starts.
                # Inline children share producer capture but never the root catalog.
                if (
                    stream is not None
                    and item.run_id == stream.run_id
                    and item.thread_id == stream.thread_id
                    and isinstance(item.event, SkillCatalogResolvedEvent)
                    and on_skill_catalog is not None
                ):
                    on_skill_catalog(item.event.catalog)
                tool_evidence.observe(item)
                display.observe(item)

            side_resolver = (
                reconstructed.model_resolver.fresh() if side_eligible and reconstructed.model_resolver else None
            )

            def observe_prefix(snapshot: PrefixSnapshot) -> None:
                nonlocal side_run_id
                side_run_id = snapshot.run_id
                self._remember_side_prefix(
                    thread_id, _WarmSidePrefix(snapshot, side_resolver, side_account, _continuation_id(thread))
                )

            bindings = RunBindings(
                unattended=self._unattended,
                browser_bindings=admission.browser_catalog.bindings,
                metadata=admission.external_context.model_copy(deep=True).metadata,
                request_context=admission.external_context.request_context(),
                tool_execution=self._tool_executions.runtime if self._tool_executions is not None else None,
                codeact_state=self._tool_executions.state(thread_id) if self._tool_executions is not None else None,
                instance=instance,
                configuration=reconstructed.run_configuration,
                environment=None if environment is None else environment.runtime,
                instruction_reference_root=None if environment is None else environment.instruction_reference_root,
                task_summary_reminder=(
                    reconstructed.task_summary_reminder(initial_input=admission.task_input)
                    if admission.schedule_origin is None
                    else None
                ),
                tool_result_directory=None if environment is None else environment.tool_result_directory,
                retained_history_directory=None if environment is None else environment.retained_history_directory,
                model_resolver=reconstructed.model_resolver,
                usage_reporter=usage_reporter,
                model_call_check=model_call_check,
                producer_observer=observe_production,
                prefix_observer=observe_prefix if side_eligible else None,
                file_media_understanding=reconstructed.file_media_understanding(previous_state.thread_id),
                working_state_observer=(
                    partial(self._work.observe, thread_id, base_continuation_id=base_continuation_id)
                    if self._work is not None
                    else None
                ),
            )
            bindings = production_run_bindings(
                bindings,
                reconstructed.definition_capability_ids,
                web=reconstructed.fresh_web_binding(),
                data_root=self._store.settings.data_root,
                thread_id=thread_id,
                object_store_policy=self._store.settings.object_store,
            )
            record_phase_result(
                preparation_span,
                status="completed",
                continuation_loaded=previous_state is not None,
                deferred_resume=deferred_resume is not None,
                capability_count=len(reconstructed.definition_capability_ids),
                environment_prepared=True,
            )
        result: HarnessRunResult[str | None] | None = None
        stream: HarnessRunStream[str | None] | HarnessRunStream[str] | None = None
        stream_entry_attempted = False
        run_error: BaseException | None = None
        excerpts: ExcerptCollector | None = None
        quiet_completion = False
        visible_reply: str | None = None
        try:
            report_dispatch(thread_id, "native")
            if admission.compact_instruction is None:
                stream = reconstructed.executable.stream(
                    prompt,
                    input_factory=input_factory,
                    bindings=bindings,
                    previous_state=previous_state,
                    compaction_result=compaction_result,
                    resume_usage=admission.resume_usage,
                    deferred_resume=deferred_resume,
                )
            else:
                stream = reconstructed.executable.stream_compact(
                    previous_state=previous_state,
                    instruction=admission.compact_instruction or None,
                    bindings=bindings,
                )
            excerpts = ExcerptCollector(thread.excerpt, run_id=stream.run_id)
            tool_evidence = ToolEvidenceCollector(
                run_id=stream.run_id, host_roots=environment.host_roots if environment is not None else None
            )
            tool_images = ToolImageCollector(
                run_id=stream.run_id,
                thread_id=thread.thread_id,
                files=self._thread_files,
                include_tool_media=admission.inbound_acp is not None,
            )
            async with self._bind_subagent_parent(
                thread_id=thread.thread_id,
                run_id=stream.run_id,
                instance=instance,
                composition=published.value,
                composition_ref=published.reference,
                external_context=admission.external_context,
            ):
                stream_entry_attempted = True
                async with stream:
                    if on_stream is not None:
                        await on_stream(stream, input_files, acp_turn)
                    async for item in stream:
                        record_skill_event(item)
                        excerpts.observe(item)
                        await self._store.usage.observe(thread_id=thread.thread_id, item=item)
                        if isinstance(item, HarnessRunResultEvent):
                            display.observe(item)
                            result = item.result
                        publication = display.drain(materialize_appends=thread_id == BOT_THREAD_ID)
                        if publication is not None:
                            try:
                                if thread_id == BOT_THREAD_ID and self._bot_display_publisher is not None:
                                    await self._bot_display_publisher(publication, False, None)
                                await self._publish_live(
                                    thread_id=thread.thread_id,
                                    run_id=stream.run_id,
                                    display=publication,
                                    base_continuation_id=base_continuation_id,
                                )
                            except Exception:
                                display.publication_failed()
        except BaseException as exc:
            run_error = exc
            if result is None and stream is not None:
                # A suspended candidate includes deferred requests as well as state.
                # Preserve the whole envelope even when cleanup/cancellation prevents delivery.
                result = stream.outcome
        finally:
            if self._mcp_apps is not None and stream is not None:
                self._mcp_apps.finish_run(stream.context)

        if result is not None:
            record_output(result.output, status=result.status)
        finalization: EnvironmentFinalization | None = None
        finalization_error: Exception | None = None
        continuation = RootContinuationSelection(status="not_available")
        with phase("finalize") as finalization_span:
            with CancelScope(shield=True):
                if thread_id == BOT_THREAD_ID and self._bot_display_publisher is not None:
                    # Retry this producer's live suffix before receipt settlement.
                    # Cancellation also publishes already visible partial text; a
                    # successful Run never needs to reopen its saved checkpoint.
                    display.publication_failed()
                    try:
                        await self._bot_display_publisher(
                            display.drain(materialize_appends=True),
                            run_error is not None,
                            result.output
                            if result is not None and isinstance(result.output, str) and run_error is None
                            else None,
                        )
                    except Exception as exc:
                        get_logger(__name__).exception("Bot terminal text publication failed: thread_id=%s", thread_id)
                        # Save native history below, but do not acknowledge an input
                        # whose final communication could not be published.
                        if run_error is None:
                            run_error = exc
                finalization_span.set_attribute("a13n.phase.step", "environment")
                try:
                    finalization = (
                        EnvironmentFinalization(cleanup_errors=(), state_publications=())
                        if environment is None
                        else environment.finalization
                    )
                except Exception as exc:
                    finalization_error = exc
                if (
                    result is not None
                    and result.failure is not None
                    and stream is not None
                    and stream.diagnostic_error is not None
                ):
                    failure = result.failure
                    # Before-model hooks execute inside the model request boundary.
                    # Preserve the Host checkpoint failure instead of blaming the model.
                    if stream.diagnostic_error is checkpoint_error:
                        if isinstance(checkpoint_error, OSError) and checkpoint_error.errno == errno.ENOSPC:
                            message = (
                                "No space left on device (ENOSPC, errno 28) while saving the conversation checkpoint. "
                                "Free disk space or expand the Harness UI data volume before continuing."
                            )
                        elif isinstance(checkpoint_error, PermissionError):
                            message = (
                                "Permission denied while saving the conversation checkpoint. "
                                "Check filesystem permissions on the Harness UI data directory; "
                                "the diagnostic report identifies the affected path."
                            )
                        else:
                            message = (
                                "The conversation checkpoint could not be saved. "
                                "Review the diagnostic report before continuing."
                            )
                        failure = failure.model_copy(update={"code": "checkpoint_save_failed", "message": message})
                    feedback = await to_thread.run_sync(
                        partial(
                            exception_feedback,
                            stream.diagnostic_error,
                            thread_id=thread.thread_id,
                            run_id=stream.run_id,
                            phase="root_execution",
                        )
                    )
                    result = result.replace(
                        failure=failure.model_copy(update={"message": f"{failure.message}\n{feedback}"})
                    )
                finalization_span.set_attribute("a13n.phase.step", "continuation")
                paused_state = self._restart.saved_state(thread_id) if self._restart is not None else None
                interrupted = (
                    self._restart.interrupted_boundary(thread_id)
                    if self._restart is not None
                    and paused_state is None
                    and isinstance(run_error, get_cancelled_exc_class())
                    else None
                )
                if paused_state is not None:
                    paused_state = terminal_state(paused_state)

                    def pause_metadata() -> tuple[Sequence[ModelMessage], _InputCommitment]:
                        history = paused_state.message_history
                        retained = (
                            ("complete" if acp_turn.pending_prompt_incorporated else "absent")
                            if acp_turn is not None
                            else native_terminal_input(history)
                        )
                        return history, retained

                    paused_history, model_input = await to_thread.run_sync(pause_metadata)
                    paused_display, selection = terminal_input(display.capture(paused_history), model_input)
                    save_excerpt = can_save_excerpt(selection)
                    paused_excerpt, paused_completions = await to_thread.run_sync(
                        lambda h=paused_history: (
                            checkpoint_excerpt(thread.excerpt, h) if save_excerpt else thread.excerpt,
                            completion_ids(h),
                        )
                    )
                    del paused_history
                    continuation = await self._select_state(
                        thread=thread,
                        superseded=run_checkpoint,
                        composition=published.reference,
                        memory_positions=reconstructed.memory_cursors.snapshot(),
                        interactive_schedules=admission.interactive_schedules,
                        accepted=deferred_resume if stream is None else stream.pending_deferred_input,
                        state=paused_state,
                        display=paused_display,
                        display_base=archive,
                        excerpt=paused_excerpt,
                        activity_changed=save_excerpt,
                        tool_completions=paused_completions,
                        **selection,
                    )
                elif interrupted is not None:
                    # Reuse the exact request boundary, without persisting partial
                    # output. An accepted owner edit is independent of the model
                    # response and may be newer than that boundary.
                    continuation = await self._interrupted_continuation(interrupted, goal_capability.goal)
                if paused_state is not None or interrupted is not None:
                    if (
                        continuation.reference is not None
                        and continuation.status == "selected"
                        and finalization is not None
                        and not finalization.cleanup_errors
                        and all(publication.status != "failed" for publication in finalization.state_publications)
                        and finalization_error is None
                        and stream is not None
                    ):
                        assert self._restart is not None
                        self._restart.saved(
                            RestartItem(
                                thread_id=thread_id,
                                root_thread_id=thread_id,
                                run_id=stream.run_id,
                                composition=published.reference,
                                checkpoint=continuation.reference,
                            )
                        )
                elif admission.compact_instruction is not None and (
                    run_error is not None or result is None or result.status != "completed"
                ):
                    # Compaction replaces the selected checkpoint only on success.
                    continuation = RootContinuationSelection(status="not_available")
                elif result is not None:
                    if result.state is not None:
                        goal_status = (
                            "cancelled"
                            if isinstance(run_error, get_cancelled_exc_class())
                            else "failed"
                            if run_error is not None
                            else result.status
                        )
                        current_state = result.state
                        updated_state = await goal_capability.finish(
                            terminal_state(current_state),
                            status=goal_status,
                            usage=result.usage,
                        )
                        if updated_state != current_state:
                            result = result.replace(state=updated_state)
                    run_completed = stream is not None and result.status == "completed" and run_error is None
                    completed_run_id = stream.run_id if stream is not None and run_completed else None
                    visible_reply = (
                        acp_turn.visible_reply if acp_turn is not None else (excerpts.visible_reply if excerpts else "")
                    ) or None
                    if thread.thread_id == BOT_THREAD_ID and completed_run_id is not None:
                        if not await self._store.bot.has_visible_result(
                            direct_reply=isinstance(result.output, str) and bool(result.output.strip())
                        ):
                            completed_run_id = None
                            quiet_completion = True
                    elif (
                        run_completed
                        and (acp_turn is None or acp_turn.silent_exit)
                        and result.output is None
                        and visible_reply is None
                    ):
                        quiet_completion = True
                        completed_run_id = None
                    result_display: DisplayHistory | None = None
                    result_completions: tuple[str, ...] | None = None
                    selection: _PromptSelection = {}
                    if result.state is not None:
                        result_history, result_completions, model_input = await terminal_metadata(
                            result.state, acp_retained=acp_turn is not None and acp_turn.pending_prompt_incorporated
                        )
                        result_display, selection = terminal_input(
                            display.capture(
                                result_history,
                                completed=run_completed,
                                schedule_quiet=admission.schedule_origin is not None and quiet_completion,
                            ),
                            model_input,
                        )
                        del result_history
                    save_excerpt = excerpts is not None and can_save_excerpt(selection)
                    continuation = await self._select_state(
                        thread=thread,
                        superseded=run_checkpoint,
                        composition=published.reference,
                        memory_positions=reconstructed.memory_cursors.snapshot(),
                        interactive_schedules=admission.interactive_schedules,
                        accepted=deferred_resume if stream is None else stream.pending_deferred_input,
                        state=result.state,
                        display_base=archive,
                        display=result_display,
                        deferred=result.deferred,
                        schedule_receipt_id=admission.schedule_receipt_id if result.deferred is not None else None,
                        completed_run_id=completed_run_id,
                        excerpt=excerpts.finish(result) if save_excerpt else thread.excerpt,
                        activity_changed=save_excerpt and excerpts.changed,
                        tool_completions=result_completions,
                        **selection,
                    )
                elif stream is not None and stream_entry_attempted:
                    try:
                        state = acp_turn.failed_state if acp_turn is not None else None
                        if state is None:
                            state = await stream.export_state()
                    except Exception as exc:
                        continuation = RootContinuationSelection(status="failed", error=exc)
                    else:
                        state = await goal_capability.finish(
                            terminal_state(state),
                            status="cancelled" if isinstance(run_error, get_cancelled_exc_class()) else "failed",
                        )

                        exported_history, exported_completions, model_input = await terminal_metadata(
                            state,
                            acp_retained=acp_turn is not None
                            and acp_turn.failed_state is not None
                            and acp_turn.pending_prompt_incorporated,
                        )
                        exported_display, selection = terminal_input(display.capture(exported_history), model_input)
                        del exported_history
                        save_excerpt = excerpts is not None and can_save_excerpt(selection)
                        continuation = await self._select_state(
                            thread=thread,
                            superseded=run_checkpoint,
                            composition=published.reference,
                            memory_positions=reconstructed.memory_cursors.snapshot(),
                            interactive_schedules=admission.interactive_schedules,
                            accepted=deferred_resume if stream is None else stream.pending_deferred_input,
                            state=state,
                            display=exported_display,
                            display_base=archive,
                            excerpt=excerpts.finish(None) if save_excerpt else thread.excerpt,
                            activity_changed=save_excerpt and excerpts.changed,
                            tool_completions=exported_completions,
                            **selection,
                        )
                else:
                    continuation = RootContinuationSelection(status="not_available")
                if (
                    side_eligible
                    and continuation.status == "selected"
                    and result is not None
                    and result.status == "completed"
                ):
                    warm = self._side_prefix(thread_id)
                    if warm is not None and warm.snapshot.run_id == side_run_id:
                        messages = result.new_messages()
                        if messages and isinstance(reply := messages[-1], ModelResponse):
                            self._remember_side_prefix(
                                thread_id,
                                replace(
                                    warm,
                                    snapshot=warm.snapshot.with_reply(reply),
                                    continuation_id=continuation.reference.logical_digest
                                    if continuation.reference
                                    else None,
                                ),
                            )
                if on_checkpoint is not None:
                    on_checkpoint(continuation)
                try:
                    await self._drain_read_models(thread.thread_id)
                finally:
                    self._pending_read_models.pop(thread.thread_id, None)
                if continuation.error is not None:
                    get_logger(__name__).error(
                        "Root continuation save failed: thread_id=%s exception_type=%s",
                        thread.thread_id,
                        type(continuation.error).__name__,
                    )
                    if run_error is not None:
                        run_error.add_note(
                            "The latest continuation could not be saved; the previous selection is unchanged."
                        )
            finalization_span.set_attribute("a13n.ui.continuation.status", continuation.status)
            phase_failed = (
                finalization_error is not None
                or continuation.error is not None
                or bool(finalization is not None and finalization.cleanup_errors)
            )
            record_phase_result(
                finalization_span,
                status="failed" if phase_failed else "completed",
                continuation_status=continuation.status,
                environment_finalized=finalization is not None,
                cleanup_error_count=len(finalization.cleanup_errors) if finalization is not None else 0,
                result_status=result.status if result is not None else "unavailable",
            )
            if (
                finalization_error is not None
                or continuation.error is not None
                or (finalization is not None and finalization.cleanup_errors)
            ):
                finalization_span.set_attribute("a13n.phase.status", "failed")
                finalization_span.set_status(StatusCode.ERROR)
        if stream is not None and self._work is not None:
            with CancelScope(shield=True):
                await self._work.finish(thread_id, stream.run_id)
        if stream is not None and self._live_hub is not None:
            with CancelScope(shield=True):
                await self._live_hub.finish_root(
                    thread_id=thread.thread_id,
                    run_id=stream.run_id,
                    saved_continuation_id=(
                        continuation.reference.logical_digest
                        if continuation.status == "selected" and continuation.reference is not None
                        else None
                    ),
                )
        if run_error is not None:
            if finalization_error is not None:
                run_error.add_note(f"Environment finalization also failed: {finalization_error!r}")
            if continuation.status == "failed" and not isinstance(run_error, get_cancelled_exc_class()):
                # Keep unknown settlement distinguishable from an ordinary startup
                # failure even when there is no terminal Harness result to project.
                feedback = await to_thread.run_sync(
                    partial(
                        exception_feedback,
                        run_error,
                        thread_id=thread_id,
                        run_id=None if stream is None else stream.run_id,
                        phase="root_finalization",
                    )
                )
                raise RunCoordinationError(
                    f"Could not save the execution continuation. Inspect the saved conversation before retrying.\n{feedback}",
                    code="continuation_selection_failed",
                ) from run_error
            raise run_error
        if result is None:
            raise RuntimeError("Harness execution did not produce a terminal result")
        if finalization is None:
            assert finalization_error is not None
            finalization = EnvironmentFinalization(
                cleanup_errors=(finalization_error,),
                state_publications=(),
            )
        return RootRunOutcome(
            result=result,
            environment=finalization,
            continuation=continuation,
            composition=published.reference,
            interaction_timeout_seconds=source.document.tools.interaction_timeout_seconds,
            post_run=stream.post_run if stream is not None else None,
            prediction_resolver=reconstructed.model_resolver if prediction is not None else None,
            usage_reporter=usage_reporter,
            visible_reply=visible_reply,
            quiet_completion=quiet_completion,
        )

    @asynccontextmanager
    async def _bind_subagent_parent(
        self,
        *,
        thread_id: str,
        run_id: str,
        instance: AgentInstanceContext,
        composition: ResolvedRunComposition,
        composition_ref: ObjectRef,
        external_context: ExternalContext,
    ) -> AsyncGenerator[None]:
        with execution_composition(composition_ref):
            operator = self._subagent_operator
            if operator is not None:
                async with operator.bind_parent_run(
                    thread_id=thread_id,
                    run_id=run_id,
                    instance=instance,
                    composition=composition,
                    composition_ref=composition_ref,
                    external_context=external_context,
                ):
                    yield
                return
            yield

    async def _required_configuration(self) -> LoadedHarnessUiConfiguration:
        source = await self._configurations.current()
        if source is None:
            raise ThreadError(
                "No accepted Harness UI configuration is selected.",
                code="configuration_not_accepted",
            )
        return source

    async def _load_run_state(
        self, thread: Thread, *, include_display: bool = True
    ) -> tuple[
        HarnessState,
        DeferredToolRequests | None,
        ObjectRef | None,
        StoredDeferredInput | None,
        dict[str, str | None],
        DisplayArchive | None,
        bool,
    ]:
        interactive_schedules = False
        accepted = None
        archive = None
        positions: dict[str, str | None] = {}
        if thread.continuation is None:
            stored = await self._store.objects.read_model(thread.initial_state, StoredThreadInitialState)
            state = stored.harness_state
            deferred = None
            composition = None
        else:
            stored_continuation = await self._store.read_continuation(
                thread.thread_id, thread.continuation, include_display=include_display, for_publication=include_display
            )
            state = stored_continuation.harness_state
            archive = stored_continuation.display
            deferred = stored_continuation.deferred_requests
            composition = stored_continuation.run_composition
            accepted = stored_continuation.accepted_input
            positions = stored_continuation.memory_cursors
            interactive_schedules = stored_continuation.interactive_schedules
        if state.thread_id != thread.thread_id:
            raise ThreadError(
                "The selected Thread state belongs to another Thread.",
                code="thread_continuation_incompatible",
            )
        return state, deferred, composition, accepted, positions, archive, interactive_schedules

    async def _select_state(
        self,
        *,
        thread: Thread,
        composition: ObjectRef,
        state: HarnessState | None,
        display: DisplayHistory | None = None,
        display_base: DisplayArchive | None = None,
        deferred: DeferredToolRequests | None = None,
        accepted: DeferredToolResume | None = None,
        excerpt: ConversationExcerpt,
        activity_changed: bool,
        completed_run_id: str | None = None,
        superseded: ObjectRef | None = None,
        memory_positions: Mapping[str, str | None] | None = None,
        tool_completions: tuple[str, ...] | None = None,
        messages: Sequence[ModelMessage] | None = None,
        terminal: bool = True,
        interactive_schedules: bool = False,
        schedule_receipt_id: str | None = None,
        execution_id: str | None = None,
        input_committed: bool = False,
        input_may_have_dispatched: bool = False,
    ) -> RootContinuationSelection:
        """Select native state with a display already frozen on the producer's event loop."""
        if state is None:
            return RootContinuationSelection(status="not_available")
        published_ref: ObjectRef | None = None

        def prepare_continuation() -> tuple[Continuation, ThreadReadModel, tuple[str, ...]]:
            continuation = Continuation(
                harness_release=harness_version,
                run_composition=composition,
                memory_cursors=dict(memory_positions or {}),
                harness_state=state,
                display=(
                    display_base.model_copy(update={"tail": display})
                    if display_base is not None
                    else DisplayArchive(tail=display)
                )
                if display is not None
                else display_base,
                excerpt=excerpt,
                deferred_requests=deferred,
                accepted_input=StoredDeferredInput.capture(accepted, state),
                interactive_schedules=interactive_schedules,
                schedule_receipt_id=schedule_receipt_id,
                created_at=datetime.now(UTC),
            )
            completions = tool_completions if tool_completions is not None else state_completion_ids(state)
            projected = project_continuation(continuation, messages=messages)
            return continuation, projected, completions

        try:
            # The request checkpoint joins this work before model execution or
            # cancellation; terminal saving starts only after stream teardown.
            # Join serialization before propagating cancellation.
            continuation, read_model, completions = await to_thread.run_sync(prepare_continuation)
            # New checkpoint payloads are immutable and privately owned until CAS.
            # Serialization, verification and compression do not need the head gate.
            published_ref = await publish_continuation(self._store.objects, continuation)
            async with checkpoint_lock(self._store.layout.root, thread.thread_id):
                settlement = await self._store.compactions.settlement(state)
                selected = await self._store.threads.select_continuation(
                    thread_id=thread.thread_id,
                    expected=thread.continuation,
                    replacement=published_ref,
                    read_model=read_model,
                    completed_run_id=completed_run_id,
                    excerpt=excerpt,
                    activity_changed=activity_changed,
                    compaction_settlement=settlement,
                    tool_completions=completions,
                    execution_id=execution_id,
                    input_committed=input_committed,
                    input_may_have_dispatched=input_may_have_dispatched,
                )
                # The CAS is already committed; this only updates the revision cache.
                if terminal and self._tool_executions is not None:
                    await self._tool_executions.mark_state_persisted(thread.thread_id, state)
                # Only this Run's previous successful checkpoint is replaceable.
                # Previous Runs, completions, and finalized restart handoffs stay immutable.
                if superseded is not None and superseded == thread.continuation and superseded != published_ref:
                    await self._remove_run_checkpoint(thread.thread_id, superseded)
        except Exception as exc:
            return RootContinuationSelection(status="failed", reference=published_ref, error=exc)
        # Checkpoint selection already committed. Coalesce the derived work and
        # display header publication off the request boundary.
        if not terminal:
            self._schedule_read_models(
                thread.thread_id, selected, published_ref, state, continuation.run_composition, messages
            )
            return RootContinuationSelection(status="selected", reference=published_ref)
        await self._drain_read_models(thread.thread_id, discard_pending=True)
        await self._publish_read_models(
            thread.thread_id, selected, published_ref, state, continuation.run_composition, messages
        )
        return RootContinuationSelection(status="selected", reference=published_ref)

    async def _interrupted_continuation(
        self, item: RestartItem, current_goal: GoalState | None
    ) -> RootContinuationSelection:
        stored = await self._store.read_continuation(
            item.thread_id, item.checkpoint, include_display=True, for_publication=True
        )
        boundary_goal = await to_thread.run_sync(saved_goal, stored.harness_state)
        if (
            boundary_goal is None
            or current_goal is None
            or boundary_goal.goal_id != current_goal.goal_id
            or boundary_goal.revision >= current_goal.revision
        ):
            return RootContinuationSelection(status="selected", reference=item.checkpoint)
        # Preserve the boundary's usage, audit, and last delivered revision. Only
        # changes committed by the owner may cross the interrupted request.
        goal = boundary_goal.model_copy(
            update={
                "revision": current_goal.revision,
                "objective": current_goal.objective,
                "goal_file_path": current_goal.goal_file_path,
            }
        )
        state = await to_thread.run_sync(with_goal, stored.harness_state, goal)
        replacement = stored.model_copy(update={"harness_state": state})
        reference: ObjectRef | None = None
        try:
            model = await to_thread.run_sync(project_continuation, replacement)
            reference = await publish_continuation(self._store.objects, replacement)
            async with checkpoint_lock(self._store.layout.root, item.thread_id):
                await self._store.threads.select_continuation(
                    thread_id=item.thread_id,
                    expected=item.checkpoint,
                    replacement=reference,
                    read_model=model,
                    activity_changed=False,
                )
        except Exception as exc:
            return RootContinuationSelection(status="failed", reference=reference, error=exc)
        return RootContinuationSelection(status="selected", reference=reference)

    async def _remove_run_checkpoint(self, thread_id: str, reference: ObjectRef) -> None:
        try:
            # A watching boundary stays rooted until its successor is durable.
            if self._restart is not None:
                batch = await self._store.restarts.get()
                if batch is not None and any(item.checkpoint == reference for item in batch.items):
                    return
            await remove_continuation(self._store.objects, reference)
        except Exception as exc:
            get_logger(__name__).warning(
                "Could not remove superseded Run checkpoint",
                extra={"thread_id": thread_id, "error_type": type(exc).__name__},
            )

    def _schedule_read_models(
        self,
        thread_id: str,
        selected: Thread,
        published_ref: ObjectRef,
        state: HarnessState,
        composition: ObjectRef | None,
        messages: Sequence[ModelMessage] | None,
    ) -> None:
        self._pending_read_models[thread_id] = (selected, published_ref, state, composition, messages)
        existing = self._read_model_tasks.get(thread_id)
        if existing is None or existing.done():
            self._read_model_tasks[thread_id] = asyncio.create_task(
                self._run_pending_read_models(thread_id),
                name=f"read-models:{thread_id}",
            )

    async def _run_pending_read_models(self, thread_id: str) -> None:
        try:
            while thread_id in self._pending_read_models:
                async with self._read_model_slots:
                    item = self._pending_read_models.pop(thread_id, None)
                    if item is None:
                        break
                    self._running_read_models.add(thread_id)
                    try:
                        await self._publish_read_models(thread_id, *item)
                    finally:
                        self._running_read_models.discard(thread_id)
        finally:
            current = self._read_model_tasks.get(thread_id)
            if current is asyncio.current_task():
                self._read_model_tasks.pop(thread_id, None)

    async def _drain_read_models(self, thread_id: str, *, discard_pending: bool = False) -> None:
        if discard_pending:
            self._pending_read_models.pop(thread_id, None)
        task = self._read_model_tasks.get(thread_id)
        if task is not None and not task.done():
            if discard_pending and thread_id not in self._running_read_models:
                # A terminal checkpoint must not wait for a disposable projection slot.
                self._read_model_tasks.pop(thread_id, None)
                task.cancel()
                return
            try:
                await asyncio.shield(task)
            except Exception:
                pass

    async def _publish_read_models(
        self,
        thread_id: str,
        selected: Thread,
        published_ref: ObjectRef,
        state: HarnessState,
        composition: ObjectRef | None,
        messages: Sequence[ModelMessage] | None,
    ) -> None:
        await self._store.publish_work(thread_id, published_ref, state)
        try:

            def header() -> DisplayHeader:
                history = messages if messages is not None else state.message_history
                return DisplayHeader(
                    run_composition=composition,
                    latest_request_tokens=next(
                        (
                            message.usage.total_tokens
                            for message in reversed(history)
                            if isinstance(message, ModelResponse) and message.usage.total_tokens > 0
                        ),
                        None,
                    ),
                    context_empty=not history,
                    title_head=selected.excerpt.first_input,
                    title_tail=selected.excerpt.latest_reply,
                    materialization_checked=True,
                )

            await self._store.display_index.select(
                thread_id, published_ref.logical_digest, await to_thread.run_sync(header)
            )
        except Exception as exc:
            get_logger("a13n_harness_ui.storage").warning(
                "Could not publish Thread display header",
                extra={"thread_id": thread_id, "error_type": type(exc).__name__},
            )

    async def _publish_live(
        self,
        *,
        thread_id: str,
        run_id: str,
        display: DisplayPublication,
        base_continuation_id: str | None,
    ) -> None:
        if self._live_hub is None:
            return
        await self._live_hub.publish(
            run_kind="root",
            root_thread_id=thread_id,
            parent_thread_id=None,
            thread_id=thread_id,
            run_id=run_id,
            events=(),
            display=display,
            base_continuation_id=base_continuation_id,
        )


class _ToolPresentationCapability(AbstractCapability[AgentContext]):
    """Join Host asset retention before the next native execution checkpoint."""

    def __init__(self, retain: Callable[[RunContext[AgentContext], AgentStreamEvent], Awaitable[None]]) -> None:
        self._retain = retain

    async def on_event(self, ctx: RunContext[AgentContext], *, event: AgentStreamEvent) -> None:
        await self._retain(ctx, event)


def _deferred_resume(
    *,
    thread: Thread,
    requests: DeferredToolRequests | None,
    response: ThreadDeferredResponse | None,
) -> DeferredToolResume | None:
    if response is None:
        return None
    if thread.continuation is None or requests is None:
        raise RunCoordinationError(
            "The selected Thread continuation has no deferred tool requests.",
            code="thread_deferred_not_pending",
        )
    if thread.continuation.logical_digest != response.expected_continuation_id:
        raise RunCoordinationError(
            "The selected Thread continuation changed before deferred response admission.",
            code="thread_continuation_conflict",
        )
    approval_ids = {request.tool_call_id for request in (entry.target_call for entry in requests.approvals)}
    external_ids = {request.tool_call_id for request in (entry.target_call for entry in requests.calls)}
    expected_ids = approval_ids | external_ids
    supplied_ids = {item.request_id for item in response.responses}
    if not supplied_ids <= expected_ids:
        raise RunCoordinationError(
            "The deferred response contains an unknown request.",
            code="thread_deferred_response_incomplete",
        )

    no_response = "The user continued without responding. No approval or result was supplied."
    approvals: dict[str, bool | DeferredToolApprovalResult] = {
        request_id: ToolDenied(no_response) for request_id in approval_ids
    }
    calls: dict[str, object] = {request_id: ToolFailed(no_response) for request_id in external_ids}
    for item in response.responses:
        if isinstance(item, ApprovalDecision):
            if item.request_id not in approval_ids:
                raise RunCoordinationError(
                    "A deferred response kind does not match its selected request.",
                    code="thread_deferred_response_kind_mismatch",
                )
            approvals[item.request_id] = (
                ToolApproved(override_args=item.override_arguments)
                if item.approved
                else ToolDenied(item.denial_message or "The tool call was denied.")
            )
        elif isinstance(item, ExternalToolResult):
            if item.request_id not in external_ids:
                raise RunCoordinationError(
                    "A deferred response kind does not match its selected request.",
                    code="thread_deferred_response_kind_mismatch",
                )
            if item.denied:
                calls[item.request_id] = ToolFailed(item.denial_message or "The external tool call was denied.")
                continue
            pending = next(
                request
                for request in (entry.target_call for entry in requests.calls)
                if request.tool_call_id == item.request_id
            )
            metadata = requests.metadata.get(item.request_id)
            if isinstance(metadata, dict) and metadata.get("kind") == "ask_user_question":
                try:
                    calls[item.request_id] = _validate_question_result(pending.args, item.result)
                except (TypeError, ValueError) as exc:
                    raise RunCoordinationError(
                        "A structured question response is invalid.",
                        code="thread_deferred_response_invalid",
                    ) from exc
            else:
                calls[item.request_id] = item.result
        else:
            raise TypeError("Unsupported deferred response item")
    try:
        results = requests.build_results(calls=calls, approvals=approvals)
        return DeferredToolResume(requests=requests, results=results)
    except (TypeError, ValueError) as exc:
        raise RunCoordinationError(
            "The deferred response cannot be represented by the selected requests.",
            code="thread_deferred_response_invalid",
        ) from exc


def _validate_question_result(arguments: object, value: object) -> dict[str, object]:
    request = AskUserQuestionRequest.model_validate(arguments)
    answers = UserQuestionAnswers.model_validate(value)
    expected = {question.question: question for question in request.questions}
    if not set(answers.answers) <= set(expected):
        raise ValueError("answer contains an unknown question")
    if set(expected) - set(answers.answers) and answers.response is None:
        raise ValueError("answer must cover every question or include a general response")
    for text, answer in answers.answers.items():
        question = expected[text]
        values = (answer,) if isinstance(answer, str) else answer
        labels = {option.label for option in question.options}
        selected = tuple(item for item in values if item in labels)
        if selected and len(selected) != len(values):
            raise ValueError("answer cannot mix option labels and free text")
        if selected and not question.multi_select and len(selected) != 1:
            raise ValueError("single-select question requires exactly one option")
    return answers.model_dump(mode="json", exclude_none=True)


__all__ = ["RootContinuationSelection", "RootRunExecutor", "RootRunOutcome"]
