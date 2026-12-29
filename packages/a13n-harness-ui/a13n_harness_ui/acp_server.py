"""Agent Client Protocol v1 adapter over the Harness UI App."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from collections.abc import Callable, Coroutine, Iterator, Sequence
from contextlib import aclosing, contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from hashlib import sha256
from importlib.metadata import version
from math import isfinite
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from a13n_harness.acp.session import PromptBlock
from a13n_harness.context import AgentContext
from a13n_harness.events import FilesystemChangedValue, TaskChangedPayload, ToolProgressPayload, UsageReportPayload
from a13n_harness.mcp_inputs import McpInputResponse
from a13n_harness.models.codex import CodexRequestModel
from a13n_harness.models.google_ai_plan import GoogleAIPlanModel
from a13n_harness.tools.approval import APPROVAL_PRESENTATION_KEY, ApprovalPresentation
from a13n_harness.tools.diagnostics import SYSTEM_FAILURE_METADATA_KEY
from a13n_harness.tools.metadata import HARNESS_TOOL_METADATA_KEY, HarnessToolMetadata
from a13n_harness.toolsets.interaction import AskUserQuestionRequest, validate_user_question_result
from a13n_stream_protocol import CustomEventAssembler
from a13n_stream_protocol.display import ItemCreation
from acp import Client, RequestError, schema
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    AgentPlanUpdate,
    AgentThoughtChunk,
    ArchiveSessionResponse,
    AuthStatusResponse,
    AvailableCommandsUpdate,
    ClientCapabilities,
    CloseSessionResponse,
    ConfigOptionUpdate,
    Cost,
    DeleteSessionResponse,
    ForkSessionResponse,
    Implementation,
    InitializeResponse,
    ListSessionsResponse,
    LoadSessionResponse,
    NewSessionResponse,
    PermissionOption,
    PlanEntry,
    PromptResponse,
    ResumeSessionResponse,
    SessionCapabilities,
    SessionInfo,
    SessionInfoUpdate,
    SessionListCapabilities,
    SessionOptionsResponse,
    SessionResumeCapabilities,
    SessionStatusResponse,
    SessionUpdateCompactionUpdate,
    SessionUpdateSubagentUpdate,
    SetSessionConfigOptionResponse,
    SetSessionTitleResponse,
    StateUpdate1,
    StateUpdate210,
    StateUpdate214,
    StateUpdate217,
    TerminalAuthMethod,
    TextContentBlock,
    ToolCallProgress,
    UnarchiveSessionResponse,
    UsageUpdate,
    UserMessageChunk,
)
from pydantic import TypeAdapter, ValidationError
from pydantic_ai import DeferredToolRequests, DeferredToolResults, RunContext, ToolFailed
from pydantic_ai.capabilities import AbstractCapability, HandleDeferredToolCalls, ValidatedToolArgs
from pydantic_ai.messages import (
    AgentStreamEvent,
    InstructionPart,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    ThinkingPart,
    ThinkingPartDelta,
    ToolCallPart,
)
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.tools import ToolApproved, ToolDefinition, ToolDenied

from a13n_harness_ui.acp_events import citation_data, diagnostic, notice
from a13n_harness_ui.acp_inspect import AcpInspection, available_commands, context_data, slash_command, usage_data
from a13n_harness_ui.acp_interactions import AcpInteractions
from a13n_harness_ui.acp_options import (
    AGENT,
    ENVIRONMENT,
    ConfigOption,
    InitialOptions,
    ModelOptions,
    host_option,
    initial_host_value,
    peer_option_id,
    peer_options,
    validate_initial,
)
from a13n_harness_ui.acp_peer_display import usage_coverage
from a13n_harness_ui.acp_prompt import composer_parts
from a13n_harness_ui.acp_sessions import AcpOption, AcpOptionChange
from a13n_harness_ui.acp_tools import AcpTool, json_preview
from a13n_harness_ui.acp_usage import AcpTurnUsage, report_data
from a13n_harness_ui.app import HarnessUiApp
from a13n_harness_ui.configuration.models import (
    CodexSubscriptionAuthentication,
    GrokSubscriptionAuthentication,
    PluginSubscriptionAuthentication,
)
from a13n_harness_ui.directory_aliases import local_root_aliases
from a13n_harness_ui.display_history import AcpThoughtSummary
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch, LocalRoots
from a13n_harness_ui.environment_profiles import FULL_CONTROL_PROFILE_ID, built_in_environment_profile
from a13n_harness_ui.errors import HarnessUiError, LivePresentationError, StoreConflictError
from a13n_harness_ui.live import LiveCursor, LiveEvent, LiveSubscription
from a13n_harness_ui.mcp_runtime.inputs import McpInputRequestView
from a13n_harness_ui.model_accounts.models import AccountProjection, AccountStoreError, Availability, RequiredAction
from a13n_harness_ui.model_controls import ModelControlSelection
from a13n_harness_ui.root_inputs import StrictRootInputs
from a13n_harness_ui.saved_output_models import ChildToolOutputLocation, RootToolOutputLocation
from a13n_harness_ui.session_mcp import PROFILE, PROFILE_VERSION, InboundAcpScope, SessionMcpServer, select_session_mcp
from a13n_harness_ui.side import SideFrame
from a13n_harness_ui.skill_input import leading_slash_skill_token, skill_tokens
from a13n_harness_ui.storage.contracts import ResolvedThreadConfiguration
from a13n_harness_ui.surfaces import (
    AcpRunModelOverrides,
    ApprovalDecision,
    BranchRequest,
    ContextUsageView,
    DeferredRequestView,
    DeferredResponseItem,
    ExternalQuestionView,
    ExternalToolResult,
    PeerSessionCost,
    RootActivityState,
    RootOperationStatus,
    RootOperationView,
    RootRunReceipt,
    SkillReference,
    ThreadConfigurationMutationInput,
    ThreadConfigurationPatch,
    ThreadConfigurationView,
    ThreadDeferredResponse,
    ThreadDetail,
    ThreadMetadataMutation,
    ThreadMetadataPatch,
    ThreadSummary,
    ToolExecutionResponse,
    TranscriptEntry,
    TranscriptPart,
)
from a13n_harness_ui.thread_files import ComposerInput
from a13n_harness_ui.thread_service import RootThreadDefaults


def _profile(kwargs: dict[str, Any]) -> dict[str, Any] | None:
    profile = kwargs.get(PROFILE)
    if profile is not None and not isinstance(profile, dict):
        raise RequestError.invalid_params({"message": "Invalid a13n request metadata."})
    if (
        profile is not None
        and "version" in profile
        and (type(profile["version"]) is not int or profile["version"] != PROFILE_VERSION)
    ):
        raise RequestError.invalid_params({"message": f"Use a13n profile version {PROFILE_VERSION}."})
    return profile


async def _finish_read_on_cancel[T](operation: Coroutine[Any, Any, T]) -> T:
    # Surface observers may be stopped while an App read owns DB cleanup.
    reader = asyncio.create_task(operation)
    try:
        return await asyncio.shield(reader)
    except asyncio.CancelledError:
        await asyncio.gather(reader, return_exceptions=True)
        raise


class _PromptCancelled(Exception):
    """The ACP turn was cancelled before the App registered an operation."""


@dataclass(slots=True)
class _Approval:
    call: ToolCallPart
    answer: asyncio.Future[ToolApproved | ToolDenied]
    metadata: dict[str, Any]


@dataclass(slots=True)
class _ToolRunning:
    call: ToolCallPart
    tool_id: str | None


type _TurnNotice = AgentThoughtChunk | str | _Approval | _ToolRunning


@dataclass(slots=True)
class _AcpChild:
    session_id: str
    parent_session_id: str
    title: str | None
    run_id: str
    execution_id: str | None = None
    thread_id: str | None = None
    finished: bool = False


@dataclass(slots=True)
class _Turn:
    turn_id: str | None
    receipt: RootRunReceipt | None = None
    cancel_requested: bool = False
    stopping: asyncio.Task[None] | None = None
    notifications: asyncio.Queue[_TurnNotice] = field(default_factory=asyncio.Queue)
    child_plans: dict[str, dict[str, PlanEntry]] = field(default_factory=dict)
    usage: AcpTurnUsage = field(default_factory=AcpTurnUsage)
    reported_usage: tuple[int, int, str | None, PeerSessionCost | None] | None = None
    peer_context: ContextUsageView | None = None
    peer_cost: PeerSessionCost | None = None
    compactions: dict[str, SessionUpdateCompactionUpdate] = field(default_factory=dict)
    custom_events: CustomEventAssembler = field(default_factory=CustomEventAssembler)
    run_id: str | None = None
    tools: dict[tuple[str, str], AcpTool] = field(default_factory=dict)
    tool_items: dict[str, AcpTool] = field(default_factory=dict)
    children: dict[str, _AcpChild] = field(default_factory=dict)
    peer_children: dict[tuple[str, str], _AcpChild] = field(default_factory=dict)
    cursor: LiveCursor | None = None
    path_roots: dict[str, Path] = field(default_factory=dict)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    path_root_checked: bool = False
    cancel_signal: asyncio.Event = field(default_factory=asyncio.Event)
    approvals: set[asyncio.Future[ToolApproved | ToolDenied]] = field(default_factory=set)
    approval_tasks: set[asyncio.Task[None]] = field(default_factory=set)

    def cancel(self) -> None:
        self.cancel_requested = True
        self.cancel_signal.set()
        for answer in self.approvals:
            if not answer.done():
                answer.set_result(ToolDenied())

    async def until_cancelled[T](self, operation: Coroutine[Any, Any, T], *, timeout: float) -> T | None:
        job = asyncio.create_task(operation)
        stop = asyncio.create_task(self.cancel_signal.wait())
        try:
            async with asyncio.timeout(timeout):
                done, _ = await asyncio.wait((job, stop), return_when=asyncio.FIRST_COMPLETED)
                return job.result() if job in done and not self.cancel_requested else None
        finally:
            job.cancel()
            stop.cancel()
            await asyncio.gather(job, stop, return_exceptions=True)


_MISSING_THREAD_CODES = {"thread_missing", "thread_not_found"}

_FEATURES = (
    "inspect",
    "events",
    "context_breakdown",
    "slash_commands",
    "steer",
    "subagents",
    "notices",
    "compaction",
)


def _session_root(thread: ThreadSummary) -> Path | None:
    if (
        thread.role == "ordinary"
        and thread.coordinator_thread_id is None
        and thread.parent_thread_id is None
        and thread.memory_scope is None
        and thread.configuration.agent_source.kind in {"agent", "acp_agent"}
        and not thread.hidden
        and thread.app_id is None
        and thread.schedule_id is None
        and (roots := thread.configuration.local_roots)
    ):
        return Path(roots[0]).resolve()
    return None


_LOCAL_ROOTS = TypeAdapter(LocalRoots)


def _roots(cwd: str, additional: Sequence[str] | None) -> tuple[str, ...]:
    try:
        return _LOCAL_ROOTS.validate_python(tuple(str(_cwd(path)) for path in (cwd, *(additional or ()))))
    except (OSError, ValueError) as exc:
        raise RequestError.invalid_params(
            {"message": "Supply up to 64 distinct, existing absolute directories."}
        ) from exc


def _match_cwd(thread: ThreadSummary, directory: str) -> None:
    if _session_root(thread) != Path(directory):
        raise RequestError.invalid_params({"message": "Use the first selected local root as cwd."})


@dataclass(slots=True)
class _Session:
    roots: tuple[str, ...]
    servers: tuple[SessionMcpServer, ...]
    meta: dict[str, Any] | None
    system: str | None = field(repr=False)
    mode: Literal["normal", "goal"] = "normal"
    push_elicitation: bool = False
    cursors: dict[str, bool] = field(default_factory=dict)
    restore_view: bool = False
    pending_decision: ThreadDetail | None = None
    override: AcpRunModelOverrides = field(default_factory=AcpRunModelOverrides)
    options: list[ConfigOption] = field(default_factory=list)
    peer: tuple[AcpOption, ...] = ()
    commands: list[schema.AvailableCommand] | None = None
    updated_at: str | None = None
    setup: SessionInfoUpdate | None = None
    dirty: bool = False
    title: str | None = None
    plan: dict[str, PlanEntry] = field(default_factory=dict)
    exclusions: dict[str, str] | None = None
    observers: set[asyncio.Task[None]] = field(default_factory=set)
    requests: set[str] = field(default_factory=set)
    questions: set[str] = field(default_factory=set)
    permission_rules: dict[tuple[str, str], bool] = field(default_factory=dict)
    background_notices: dict[str, None] = field(default_factory=dict)

    @property
    def environment(self) -> EnvironmentSelectionPatch:
        return EnvironmentSelectionPatch(local_roots=self.roots, default_environment="workspace")

    @property
    def scope(self) -> InboundAcpScope:
        return InboundAcpScope(self.environment, self.servers, self.system, push_elicitation=self.push_elicitation)


class AcpAgent:
    def __init__(
        self, app: HarnessUiApp, *, unattended: bool = False, defaults: RootThreadDefaults | None = None
    ) -> None:
        self.app = app
        self.defaults = defaults or RootThreadDefaults()
        self.unattended = unattended
        self.client: Client
        self.initialized = False
        self.client_supports_compaction = False
        self.interactions = AcpInteractions(None)
        self.client_supports_notices = False
        self.client_supports_cursors = False
        self.client_supports_subagents = False
        self.profile_events = False
        self.profile_breakdown = False
        self.slash_commands = not unattended
        self.terminal_auth_advertised = False
        self.disconnected = False
        self.changing: set[str] = set()
        self.sessions: dict[str, _Session] = {}
        self.turns: dict[str, _Turn] = {}
        self._session_updates = asyncio.Lock()

    def _observers(self) -> Iterator[asyncio.Task[None]]:
        for session in self.sessions.values():
            yield from session.observers

    def on_connect(self, conn: Client) -> None:
        self.client = conn

    def disconnect(self) -> None:
        self.disconnected = True
        # Only the App owns Runs. Stop waiting for their settlement in the
        # transport when no peer remains to receive the result.
        for observer in self._observers():
            observer.cancel()
        for turn in self.turns.values():
            turn.cancel()
            if turn.stopping is not None:
                turn.stopping.cancel()

    async def join_child_observers(self) -> None:
        await asyncio.gather(*tuple(self._observers()), return_exceptions=True)

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: ClientCapabilities | dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> InitializeResponse:
        capabilities = ClientCapabilities.model_validate(client_capabilities or {})
        session = capabilities.session
        self.interactions = AcpInteractions(None if self.unattended else capabilities.elicitation)
        profile = _profile(capabilities.field_meta or {}) or {}
        self.initialized = True
        self.client_supports_compaction = session is not None and session.compaction is not None
        self.client_supports_notices = session is not None and session.notices is not None
        self.client_supports_cursors = session is not None and session.cursors is not None
        self.client_supports_subagents = capabilities.subagents is not None
        self.profile_events = profile.get("events") is True
        self.profile_breakdown = profile.get("contextBreakdown") is True
        self.slash_commands = profile.get("slashCommands", not self.unattended) is True
        auth = capabilities.auth
        self.terminal_auth_advertised = not self.unattended and auth is not None and auth.terminal is True
        return InitializeResponse(
            auth_methods=[
                TerminalAuthMethod(
                    id="setup", name="Set up Harness UI", description="Connect a model in Harness UI.", args=["--setup"]
                )
            ]
            if self.terminal_auth_advertised
            else None,
            field_meta={
                "steering": {"supported": True},
                PROFILE: {"version": PROFILE_VERSION, "unattended": self.unattended, "features": list(_FEATURES)},
            },
            protocol_version=1,
            agent_info=Implementation(name="a13n-harness-ui", title="Harness UI", version=version("a13n-harness-ui")),
            agent_capabilities=AgentCapabilities(
                load_session=True,
                auth=schema.AgentAuthCapabilities(status=schema.AuthStatusCapabilities()),
                prompt_capabilities=schema.PromptCapabilities(image=True, audio=True, embedded_context=True),
                mcp_capabilities=schema.McpCapabilities(http=True, sse=True),
                session_capabilities=SessionCapabilities(
                    resume=SessionResumeCapabilities(),
                    list=SessionListCapabilities(),
                    additional_directories=schema.SessionAdditionalDirectoriesCapabilities(),
                    system_prompt=schema.SessionSystemPromptCapabilities(),
                    close=schema.SessionCloseCapabilities(),
                    options=schema.SessionOptionsCapabilities(),
                    title=schema.SessionTitleCapabilities(),
                    delete=schema.SessionDeleteCapabilities(),
                    fork=schema.SessionForkCapabilities(),
                    archive=schema.SessionArchiveCapabilities(),
                    status=schema.SessionStatusCapabilities(),
                ),
            ),
        )

    def _require_initialized(self) -> None:
        if not self.initialized:
            raise RequestError.invalid_request({"message": "Call initialize first."})

    def _require_session(self, session_id: str) -> None:
        self._require_initialized()
        if session_id not in self.sessions:
            raise RequestError.resource_not_found(session_id)

    @contextmanager
    def _claim(self, session_id: str, *, allow_turn: bool = False) -> Iterator[None]:
        self._require_initialized()
        if session_id in self.changing or (not allow_turn and session_id in self.turns):
            raise RequestError.invalid_request({"message": "The session is busy."})
        self.changing.add(session_id)
        try:
            yield
        except HarnessUiError as exc:
            raise _app_error(exc) from exc
        finally:
            self.changing.remove(session_id)

    async def auth_status(self, **kwargs: Any) -> AuthStatusResponse:
        self._require_initialized()
        source = await self.app.current_configuration()
        if source is None:
            return AuthStatusResponse(state="unauthenticated")
        try:
            configuration = self.app.cwd_session_configuration(source, Path.cwd().resolve(), self.defaults)
            if configuration is None:
                return AuthStatusResponse(state="unauthenticated")
            agent = source.agents.get(configuration.agent_source.id)
            if agent is None:
                return AuthStatusResponse(state="unknown")
            model_id = configuration.default_model_id or agent.model
            if model_id is None or (model := source.models.get(model_id)) is None:
                return AuthStatusResponse(state="unauthenticated")
            auth = model.authentication
            if auth.kind == "api_key":
                usable = (
                    bool(os.environ.get(auth.env, "").strip())
                    if auth.env
                    else any(key.credential_ref == auth.credential_ref for key in await self.app.list_api_keys())
                )
            elif isinstance(
                auth,
                (CodexSubscriptionAuthentication, GrokSubscriptionAuthentication, PluginSubscriptionAuthentication),
            ):
                provider = (
                    auth.provider
                    if isinstance(auth, PluginSubscriptionAuthentication)
                    else auth.kind.removesuffix("_subscription")
                )
                group = source.subscription_groups.get(auth.group or f"{provider}-default")
                if group is not None:
                    accounts = tuple(member.account for member in group.accounts)
                elif isinstance(auth, PluginSubscriptionAuthentication):
                    accounts = (f"acct-{provider}-default",)
                else:
                    accounts = ()
                usable = False
                for account_id in accounts:
                    try:
                        account = await self.app.inspect_subscription_account(account_id, enabled_only=True)
                    except AccountStoreError:
                        continue
                    if _account_usable(account):
                        usable = True
                        break
            else:
                provider = (
                    auth.provider if auth.kind == "plugin_subscription" else auth.kind.removesuffix("_subscription")
                )
                account = await self.app.inspect_model_account(provider)
                if account.availability in {Availability.UNSUPPORTED, Availability.INCOMPATIBLE}:
                    return AuthStatusResponse(state="unknown")
                usable = _account_usable(account)
        except (HarnessUiError, AccountStoreError, OSError):
            return AuthStatusResponse(state="unknown")
        return AuthStatusResponse(state="authenticated" if usable else "unauthenticated")

    async def _saved(self, session_id: str) -> ThreadDetail:
        self._require_initialized()
        try:
            detail = await self.app.get_thread(session_id)
        except HarnessUiError as exc:
            if exc.code in _MISSING_THREAD_CODES:
                raise RequestError.resource_not_found(session_id) from exc
            raise _app_error(exc) from exc
        if _session_root(detail.thread) is None:
            raise RequestError.invalid_params(
                {"message": "Select a visible independent Agent Thread with a local root."}
            )
        return detail

    def _candidate(
        self, cwd: str, mcp_servers: Sequence[object] | None, kwargs: dict[str, Any]
    ) -> tuple[_Session, InitialOptions]:
        self._require_initialized()
        roots = _roots(cwd, kwargs.get("additional_directories"))
        initial = kwargs.get("config_options") or []
        validate_initial(initial)
        system = None
        if (prompt := kwargs.get("system_prompt")) is not None:
            if prompt.mode != "append" or any(not isinstance(part, TextContentBlock) for part in prompt.content):
                raise RequestError.invalid_params({"message": "Only appended text instructions are supported."})
            system = "\n".join(part.text for part in prompt.content)
            if not system.strip():
                raise RequestError.invalid_params({"message": "Supply nonblank instructions."})
        servers, meta = select_session_mcp(Path(roots[0]), mcp_servers, _profile(kwargs), unattended=self.unattended)
        return _Session(
            roots, servers, meta, system, push_elicitation=self.interactions.form or self.interactions.url
        ), initial

    async def _open(
        self, session: _Session, initial: InitialOptions, thread: ThreadSummary, *, replay: ThreadDetail | None = None
    ) -> None:
        session_id = thread.thread_id
        if replay is not None:
            await self._replay_history(session_id, replay.continuation_id)
        selection = await self._model_options(session_id)
        if thread.configuration.agent_source.kind == "acp_agent":
            session.peer = await self.app.prepare_inbound_acp(session_id, session.scope)
            for option in initial:
                if any(
                    peer_option_id(item.id) == option.config_id
                    and (
                        isinstance(option.value, bool)
                        if isinstance(item.value, bool)
                        else any(choice.value == option.value for choice in item.choices)
                    )
                    for item in session.peer
                ):
                    session.peer = await self._write_peer_option(session_id, session, option.config_id, option.value)
        else:
            session.override = selection.initial(initial)
        session.options = await self._config_options(thread.configuration, session=session, model=selection)
        session.setup = SessionInfoUpdate(title=thread.title, updated_at=thread.updated_at.isoformat())
        await self._detach(session_id)
        self.sessions[session_id] = session

    async def new_session(
        self, cwd: str, mcp_servers: Sequence[object] | None = None, **kwargs: Any
    ) -> NewSessionResponse:
        session, initial = self._candidate(cwd, mcp_servers, kwargs)
        directory = Path(session.roots[0])
        defaults = replace(
            self.defaults,
            agent_id=initial_host_value(initial, AGENT) or self.defaults.agent_id,
            environment_profile_id=initial_host_value(initial, ENVIRONMENT) or self.defaults.environment_profile_id,
            local_roots=session.roots,
            default_environment="workspace",
        )
        try:
            selected = await self._creation_configuration(directory, defaults)
            if self.terminal_auth_advertised and not await self._agent_ready(selected):
                await self.app.reload_configuration()
                selected = await self._creation_configuration(directory, defaults)
                if not await self._agent_ready(selected):
                    raise RequestError.auth_required({"message": "Run a13n-harness-ui acp --setup to connect a model."})
            project_id = await self.app.ensure_cwd_project(directory)
            thread = await self.app.create_thread(defaults=replace(defaults, project_id=project_id))
            await self._open(session, initial, thread)
        except HarnessUiError as exc:
            raise _app_error(exc) from exc
        return NewSessionResponse(
            session_id=thread.thread_id,
            field_meta=session.meta,
            config_options=[*session.options],
            modes=self._modes(session),
        )

    async def resume_session(
        self, session_id: str, cwd: str, mcp_servers: Sequence[object] | None = None, **kwargs: Any
    ) -> ResumeSessionResponse:
        session, _ = await self._admit_existing_session(session_id, cwd, mcp_servers, kwargs)
        return ResumeSessionResponse(
            field_meta=session.meta, config_options=[*session.options], modes=self._modes(session)
        )

    async def load_session(
        self, session_id: str, cwd: str, mcp_servers: Sequence[object] | None = None, **kwargs: Any
    ) -> LoadSessionResponse:
        session, _ = await self._admit_existing_session(session_id, cwd, mcp_servers, kwargs, replay=True)
        return LoadSessionResponse(
            field_meta=session.meta, config_options=[*session.options], modes=self._modes(session)
        )

    async def fork_session(
        self,
        session_id: str,
        cwd: str,
        cursor_id: str | None = None,
        mcp_servers: Sequence[object] | None = None,
        **kwargs: Any,
    ) -> ForkSessionResponse:
        session, target = await self._admit_existing_session(
            session_id, cwd, mcp_servers, kwargs, fork=True, cursor_id=cursor_id
        )
        return ForkSessionResponse(
            session_id=target, field_meta=session.meta, config_options=[*session.options], modes=self._modes(session)
        )

    @staticmethod
    def _modes(session: _Session) -> schema.SessionModeState:
        return schema.SessionModeState(
            current_mode_id=session.mode,
            available_modes=[
                schema.SessionMode(id="normal", name="Normal", description="Run a normal conversation turn."),
                schema.SessionMode(id="goal", name="Goal", description="Start a Goal with the next prompt."),
            ],
        )

    async def set_session_mode(self, session_id: str, mode_id: str, **kwargs: Any) -> schema.SetSessionModeResponse:
        self._require_session(session_id)
        if mode_id not in {"normal", "goal"}:
            raise RequestError.invalid_params({"message": "Choose normal or goal mode."})
        with self._claim(session_id):
            session = self.sessions[session_id]
            if session.mode != mode_id:
                session.mode = "goal" if mode_id == "goal" else "normal"
                await self.client.session_update(session_id, schema.CurrentModeUpdate(current_mode_id=session.mode))
        return schema.SetSessionModeResponse()

    async def _publish_cursors(self, session_id: str, session: _Session) -> None:
        if not self.client_supports_cursors or self.sessions.get(session_id) is not session:
            return
        points = await self.app.branch_points(session_id)
        enabled = {_cursor_id(key) for key, point in points.points.items() if point.branch}
        for cursor_id in session.cursors.keys() - enabled:
            if session.cursors[cursor_id]:
                await self.client.session_update(
                    session_id, schema.SessionUpdateCursorUpdate(cursor_id=cursor_id, capabilities=None)
                )
                session.cursors[cursor_id] = False
        for cursor_id in sorted(enabled):
            if session.cursors.get(cursor_id):
                continue
            await self.client.session_update(
                session_id,
                schema.SessionUpdateCursorUpdate(
                    cursor_id=cursor_id,
                    capabilities=schema.CursorCapabilities(fork=schema.CursorForkCapabilities()),
                    anchor=schema.CursorAnchor7(type="_a13n_turn_boundary")
                    if cursor_id not in session.cursors
                    else None,
                ),
            )
            session.cursors[cursor_id] = True

    async def _admit_existing_session(
        self,
        session_id: str,
        cwd: str,
        mcp_servers: Sequence[object] | None,
        metadata: dict[str, Any],
        *,
        replay: bool = False,
        fork: bool = False,
        cursor_id: str | None = None,
    ) -> tuple[_Session, str]:
        session, initial = self._candidate(cwd, mcp_servers, metadata)
        with self._claim(session_id):
            detail = await self._saved(session_id)
            thread = detail.thread
            _match_cwd(thread, session.roots[0])
            if thread.archived:
                raise RequestError.invalid_params({"message": "Unarchive the Thread before reopening."})
            if await self.app.active_root_operation(session_id) is not None or (fork and detail.deferred_requests):
                raise RequestError.invalid_request(
                    {"message": "Finish active runs and resolve pending decisions before reopening."}
                )
            if fork:
                patch = {}
                agent_id = initial_host_value(initial, AGENT)
                profile = initial_host_value(initial, ENVIRONMENT)
                _check_agent_environment(
                    agent_id or thread.configuration.agent_source.id,
                    profile or thread.configuration.environment_profile_id,
                )
                if agent_id is not None:
                    source = await self.app.current_configuration()
                    if source is None or (agent_id not in source.agents and agent_id not in source.acp_agents):
                        raise RequestError.invalid_params({"message": "Choose a configured Agent."})
                    patch.update(agent_id=agent_id, default_model_id=None, model_controls=ModelControlSelection())
                if profile is not None:
                    if not any(item.profile_id == profile for item in await self.app.environment_profiles()):
                        raise RequestError.invalid_params({"message": "Choose an available Environment profile."})
                    patch["environment_profile_id"] = profile
                configuration_patch = ThreadConfigurationPatch.model_validate(patch) if patch else None
                if cursor_id is None:
                    thread = await self.app.fork_thread(
                        session_id, local_roots=session.roots, default_environment="workspace"
                    )
                else:
                    points = await self.app.branch_points(session_id)
                    turn_key = next(
                        (key for key, point in points.points.items() if point.branch and _cursor_id(key) == cursor_id),
                        None,
                    )
                    if turn_key is None:
                        raise RequestError.invalid_params({"message": "This cursor is not a saved fork boundary."})
                    thread = await self.app.branch_thread(
                        session_id,
                        BranchRequest(expected_continuation_id=points.source, turn_key=turn_key, side="after"),
                        local_roots=session.roots,
                        default_environment="workspace",
                    )
                if configuration_patch is not None:
                    thread = await self._write_configuration(thread, configuration_patch)
            session.restore_view = not fork
            session.pending_decision = detail if detail.deferred_requests else None
            await self._open(session, initial, thread, replay=detail if replay else None)
            return session, thread.thread_id

    async def _detach(self, session_id: str) -> None:
        if session := self.sessions.pop(session_id, None):
            for observer in session.observers:
                observer.cancel()
            await asyncio.gather(*session.observers, return_exceptions=True)

    async def _close(self, session_id: str) -> None:
        if turn := self.turns.get(session_id):
            await self.cancel(session_id)
            await turn.done.wait()
        await self._detach(session_id)
        await self.app.close_inbound_acp(session_id)

    async def close_session(self, session_id: str, **kwargs: Any) -> CloseSessionResponse:
        with self._claim(session_id, allow_turn=True):
            await self._close(session_id)
        return CloseSessionResponse()

    async def session_status(self, session_id: str, **kwargs: Any) -> SessionStatusResponse:
        thread = (await self._saved(session_id)).thread
        return SessionStatusResponse(status="open" if session_id in self.sessions and not thread.archived else "saved")

    async def _metadata(self, thread: ThreadSummary, patch: ThreadMetadataPatch) -> ThreadSummary:
        return await self.app.update_thread_metadata(
            thread_id=thread.thread_id,
            mutation=ThreadMetadataMutation(expected_version=thread.metadata_version, patch=patch),
        )

    async def set_session_title(self, session_id: str, title: str, **kwargs: Any) -> SetSessionTitleResponse:
        title = title.strip()
        if not 1 <= len(title) <= 512:
            raise RequestError.invalid_params({"message": "Supply a title of 1 to 512 characters."})
        with self._claim(session_id, allow_turn=True):
            thread = (await self._saved(session_id)).thread
            saved = await self._metadata(thread, ThreadMetadataPatch(title=title))
            if (session := self.sessions.get(session_id)) is not None and session.setup is not None:
                session.dirty = True
            assert saved.title is not None
            return SetSessionTitleResponse(title=saved.title)

    async def archive_session(self, session_id: str, **kwargs: Any) -> ArchiveSessionResponse:
        with self._claim(session_id, allow_turn=True):
            await self._close(session_id)
            thread = (await self._saved(session_id)).thread
            if not thread.archived:
                await self._metadata(thread, ThreadMetadataPatch(archived=True))
        return ArchiveSessionResponse()

    async def unarchive_session(self, session_id: str, **kwargs: Any) -> UnarchiveSessionResponse:
        with self._claim(session_id, allow_turn=True):
            thread = (await self._saved(session_id)).thread
            if thread.archived:
                await self._metadata(thread, ThreadMetadataPatch(archived=False))
        return UnarchiveSessionResponse()

    async def delete_session(self, session_id: str, **kwargs: Any) -> DeleteSessionResponse:
        with self._claim(session_id):
            try:
                thread = (await self._saved(session_id)).thread
            except RequestError as exc:
                if exc.code != -32002:
                    raise
            else:
                await self.app.delete_thread(thread_id=session_id, expected_version=thread.metadata_version)
            await self._detach(session_id)
        return DeleteSessionResponse()

    async def _replay_history(self, session_id: str, continuation_id: str | None) -> None:
        # The App pages backward from the newest entries. Send only the primary entries in forward order.
        pages: list[tuple[TranscriptEntry, ...]] = []
        cursor = None
        while True:
            page = await self.app.get_thread_transcript(
                thread_id=session_id, expected_continuation_id=continuation_id, cursor=cursor, limit=100
            )
            pages.append(page.entries)
            cursor = page.next_cursor
            if cursor is None:
                break
        configuration = (await self._saved(session_id)).thread.configuration
        profile = built_in_environment_profile(configuration.environment_profile_id)
        paths = {}
        if (
            profile is not None
            and profile.adapter_key in {"a13n.native-project-root", "a13n.local-envd-project-root"}
            and not configuration.environment_bindings
        ):
            roots = configuration.local_roots
            paths = dict(zip(local_root_aliases(roots), map(Path, roots), strict=True))
        tools: dict[str, AcpTool] = {}
        attachments: set[str] = set()
        for entries in reversed(pages):
            for entry in entries:
                for index, part in enumerate(entry.parts):
                    message_id = part.display_id or f"history-{entry.position}-{index}"
                    meta = part.metadata.model_extra or {}
                    if meta.get("a13n.acp.scope") is not None:
                        continue
                    if self.client_supports_compaction and meta.get("a13n.context") == "compaction" and part.text:
                        await self.client.session_update(
                            session_id,
                            schema.SessionUpdateCompactionUpdate(
                                compaction_id=message_id,
                                status="completed",
                                summary=[TextContentBlock(text=part.text)],
                            ),
                        )
                        continue
                    if part.kind == "thinking":
                        thought_id = meta.get("a13n.acp.thought")
                        if part.text and isinstance(thought_id, str):
                            await self.client.session_update(
                                session_id,
                                AgentThoughtChunk(content=TextContentBlock(text=part.text), message_id=thought_id),
                            )
                        continue
                    if not part.metadata.display:
                        continue
                    if part.kind in {"user", "media"}:
                        block = await self._replay_input(session_id, part, attachments)
                        if block is not None:
                            await self.client.session_update(
                                session_id, UserMessageChunk(content=block, message_id=message_id)
                            )
                    elif part.kind == "assistant" and part.text:
                        await self.client.session_update(
                            session_id,
                            AgentMessageChunk(
                                content=TextContentBlock(text=part.text),
                                message_id=message_id,
                            ),
                        )
                    elif part.kind == "tool_call" and part.tool_call_id and part.tool_name:
                        tool = tools[part.tool_call_id] = AcpTool(part.tool_call_id, part.tool_name, paths)
                        if isinstance(peer_tool := meta.get("acp"), dict):
                            await self._peer_tool(session_id, tool, peer_tool, announce=False)
                        tool.display_id = part.display_id
                        tool.argument(part.value if part.value is not None else part.text)
                        tool.truncated |= part.value_omitted
                        await self._send_tool(session_id, tool)
                    elif (
                        part.tool_call_id
                        and (tool := tools.get(part.tool_call_id)) is not None
                        and part.kind in {"tool_result", "retry"}
                    ):
                        tool.finish(
                            part.value if part.value is not None else part.content_parts or part.text,
                            outcome=part.outcome or ("retried" if part.kind == "retry" else "success"),
                        )
                        tool.duration_ms = part.duration_ms
                        tool.truncated |= part.value_omitted
                        if part.applied_edit is not None:
                            tool.applied_edit(part.applied_edit.model_dump(mode="json"))
                        for location in part.host_locations:
                            tool.add_location(location.alias, location.path, line=location.line)
                        for image in part.tool_images[:4]:
                            block = await self._attachment_block(session_id, image.attachment.attachment_id)
                            if isinstance(block, schema.ImageContentBlock | schema.AudioContentBlock):
                                tool.media.append(schema.ContentToolCallContent(content=block))
                        await self._send_tool(session_id, tool)

    async def _replay_input(self, session_id: str, part: TranscriptPart, seen: set[str]) -> PromptBlock | None:
        meta = (part.metadata.model_extra or {}).get("harness_ui")
        if isinstance(meta, dict) and isinstance(attachment := meta.get("attachment"), dict):
            if isinstance(attachment_id := attachment.get("attachment_id"), str):
                if attachment_id in seen:
                    return None
                if (block := await self._attachment_block(session_id, attachment_id)) is not None:
                    seen.add(attachment_id)
                    return block
        return TextContentBlock(text=part.text) if part.text else None

    async def _attachment_block(self, session_id: str, attachment_id: str) -> PromptBlock | None:
        try:
            item, data = await self.app.read_thread_attachment(thread_id=session_id, attachment_id=attachment_id)
        except HarnessUiError:
            return None
        encoded = base64.b64encode(data).decode("ascii")
        if item.media_type.startswith("image/"):
            return schema.ImageContentBlock(data=encoded, mime_type=item.media_type)
        if item.media_type.startswith("audio/"):
            return schema.AudioContentBlock(data=encoded, mime_type=item.media_type)
        from urllib.parse import quote

        return schema.EmbeddedResourceContentBlock(
            resource=schema.BlobResourceContents(
                uri=f"attachment://{attachment_id}/{quote(item.name, safe='')}",
                blob=encoded,
                mime_type=item.media_type,
            )
        )

    async def list_sessions(
        self, cwd: str | None = None, cursor: str | None = None, archived: str | None = None, **kwargs: Any
    ) -> ListSessionsResponse:
        self._require_initialized()
        directory = _cwd(cwd) if cwd is not None else None
        if archived not in (None, "exclude", "include", "only"):
            raise RequestError.invalid_params({"message": "Unknown archive filter."})

        def eligible_root(thread: ThreadSummary) -> Path | None:
            if archived != "include" and thread.archived != (archived == "only"):
                return None
            if thread.root_activity.state == RootActivityState.inactive:
                root = _session_root(thread)
                if directory is None or root == directory:
                    return root
            return None

        sessions: list[SessionInfo] = []
        try:
            while True:
                page = await self.app.list_threads(
                    independent_only=True, include_archived=archived in ("only", "include"), cursor=cursor
                )
                for candidate in page.threads:
                    if eligible_root(candidate) is None:
                        continue
                    try:
                        detail = await self.app.get_thread(candidate.thread_id)
                    except HarnessUiError as exc:
                        if exc.code in _MISSING_THREAD_CODES:
                            continue
                        raise
                    thread = detail.thread
                    root = eligible_root(thread)
                    if root is None or not root.is_dir():
                        continue
                    session = self.sessions.get(thread.thread_id)
                    roots = session.roots if session else thread.configuration.local_roots
                    sessions.append(
                        SessionInfo(
                            session_id=thread.thread_id,
                            cwd=str(root),
                            additional_directories=list(roots[1:]),
                            archived=thread.archived,
                            title=thread.title,
                            updated_at=thread.updated_at.isoformat(),
                        )
                    )
                cursor = page.next_cursor
                if sessions or cursor is None:
                    return ListSessionsResponse(sessions=sessions, next_cursor=cursor)
        except HarnessUiError as exc:
            raise _app_error(exc) from exc

    async def prompt(self, session_id: str, prompt: Sequence[object], **kwargs: Any) -> PromptResponse:
        self._require_session(session_id)
        mode = self.sessions[session_id].mode
        if self.slash_commands and (command := slash_command(prompt)) is not None:
            name, tail = command
            if name != "goal" or tail.strip() in {"", "status", "cancel"}:
                return await self._prompt_command(session_id, name, tail)
            verb, *objective = tail.split(maxsplit=1)
            prompt = [TextContentBlock(text=(objective[0] if objective else "") if verb == "start" else tail)]
            mode = "goal"
        parts = composer_parts(prompt)
        profile = _profile(kwargs)
        turn_id = None if profile is None or "turnId" not in profile else _identifier(profile["turnId"])
        ids = None if profile is None else profile.get("inputIds")
        if ids is not None and (not isinstance(ids, list) or len(ids) != len(parts) or len(ids) > 256):
            raise RequestError.invalid_params({"message": "Supply one input ID per prompt content block."})
        input_ids = [] if ids is None else [_identifier(value) for value in ids]
        if len(set(input_ids)) != len(input_ids):
            raise RequestError.invalid_params({"message": "Input IDs must be unique within the turn."})
        if session_id in self.turns or session_id in self.changing:
            raise RequestError.invalid_request(
                {"message": "An ACP turn is already open; use _session/steering or wait for session/prompt to finish."}
            )
        session = self.sessions[session_id]
        message = ComposerInput(parts=parts)
        if mode == "goal" and not message.text.strip():
            raise RequestError.invalid_params({"message": "A Goal requires a task description."})
        turn = self.turns[session_id] = _Turn(turn_id)

        def check_admission() -> None:
            if turn.cancel_requested or self.disconnected:
                raise _PromptCancelled

        inputs = StrictRootInputs(turn.notifications.put_nowait)
        if input_ids:
            message = replace(message, source_id=inputs.prompt(input_ids))
        result = None
        try:
            async with self.app.watch_thread(root_thread_id=session_id) as watch:
                check_admission()
                tasks = (await self.app.thread_work(thread_id=session_id, include=("tasks",))).tasks.page
                plan = session.plan.copy() if tasks is not None and tasks.omitted else {}
                if tasks is not None:
                    plan.update(
                        (task.task_id, _plan_entry(task.task_id, task.subject, task.status)) for task in tasks.tasks
                    )
                session.plan = plan
                session.exclusions = None
                capabilities = self._turn_capabilities(session_id, session, turn)
                await self.app._submit_thread(
                    thread_id=session_id,
                    prompt=message,
                    ingress="acp_client",
                    mode=mode,
                    strict_inputs=inputs,
                    skill_references=await self._skill_references(session_id, message),
                    run_capabilities=capabilities,
                    model_overrides=session.override,
                    environment=session.environment,
                    inbound_acp=session.scope,
                    on_admitted=lambda receipt: setattr(turn, "receipt", receipt),
                    before_admit=check_admission,
                )
                if mode == "goal" and session.mode == "goal":
                    session.mode = "normal"
                    await self.client.session_update(session_id, schema.CurrentModeUpdate(current_mode_id="normal"))
                if turn.cancel_requested and not self.disconnected:
                    self._request_stop(turn)
                result = await self._stream(session_id, turn, watch.events)
            if self.client_supports_subagents and turn.cursor is not None and self._has_live_children(turn):
                observer = asyncio.create_task(self._watch_children(session_id, turn, turn.cursor))
                session.observers.add(observer)
                observer.add_done_callback(session.observers.discard)
            for (tool_session, _), tool in tuple(turn.tools.items()):
                if tool_session == session_id and tool.status in {"pending", "in_progress"}:
                    tool.finish(None, outcome="interrupted")
                    await self.client.session_update(tool_session, ToolCallProgress(**tool.fields(only_status=True)))
            if result.status is RootOperationStatus.cancelled:
                usage, turn_data = turn.usage.aggregate()
                return PromptResponse(
                    stop_reason="cancelled",
                    usage=usage,
                    field_meta={
                        PROFILE: {
                            "runId": turn.run_id,
                            "turnUsage": turn_data,
                        }
                    },
                )
            if result.status is not RootOperationStatus.completed or result.outcome is None:
                failure = result.failure or (result.outcome.execution.failure if result.outcome is not None else None)
                if failure is not None and failure.code == "acp_auth_required":
                    raise RequestError.auth_required(
                        {"code": failure.code, "message": "Sign in to the external ACP Agent on the Host."}
                    )
                raise RequestError.internal_error({"code": failure.code if failure else result.status.value})
            run = result.outcome.execution
            final_output, clipped = json_preview(run.output)
            if clipped:
                final_output = None
            final: dict[str, Any] = {
                "runId": result.run_id,
                "finalOutput": final_output,
                "finalOutputOmitted": run.output_omitted or clipped,
            }
            continuation = result.outcome.continuation
            if continuation.status != "selected" or continuation.continuation_id is None:
                failure = continuation.failure
                raise RequestError.internal_error({"code": failure.code if failure else "continuation_not_selected"})
            truncated_tools = {
                tool.display_id: tool
                for (owner, _), tool in turn.tools.items()
                if owner == session_id and tool.output_truncated and tool.display_id is not None
            }
            ids = tuple(truncated_tools)
            for offset in range(0, len(ids), 32):
                targets = await self.app.saved_tool_output_targets(
                    session_id,
                    continuation.continuation_id,
                    ids[offset : offset + 32],
                )
                for target in targets:
                    if not isinstance(target.location, RootToolOutputLocation):
                        continue
                    tool = truncated_tools[target.location.display_id]
                    tool.saved_output_target = target.model_dump(mode="json")
                    await self.client.session_update(session_id, ToolCallProgress(**tool.fields(only_status=True)))
            page = await self.app.get_thread_transcript(
                thread_id=session_id, expected_continuation_id=continuation.continuation_id, limit=1
            )
            if page.turns and (position := page.turns[-1].final_position) is not None:
                final["finalMessage"] = {
                    "continuationId": continuation.continuation_id,
                    "position": position,
                }
            native_usage, turn_data = turn.usage.aggregate()
            context = await self._turn_context(session_id, turn)
            final.update(
                turnUsage=turn_data,
                threadUsage=usage_data(await self.app.thread_usage(thread_id=session_id)),
                contextUsage=context_data(context, breakdown=self.profile_breakdown),
            )
            await self._publish_cursors(session_id, session)
            return PromptResponse(stop_reason="end_turn", usage=native_usage, field_meta={PROFILE: final})
        except _PromptCancelled:
            return PromptResponse(stop_reason="cancelled")
        except LivePresentationError as exc:
            raise RequestError.internal_error({"code": exc.code}) from exc
        except HarnessUiError as exc:
            if self.terminal_auth_advertised and exc.code == "agent_model_required":
                raise RequestError.auth_required({"code": exc.code, "message": str(exc)}) from exc
            raise _app_error(exc) from exc
        finally:
            try:
                if not self.disconnected and result is None and turn.receipt is not None:
                    self._request_stop(turn)
                if not self.disconnected and turn.stopping is not None:
                    await self._join_stop(turn.stopping)
            finally:
                for task in turn.approval_tasks:
                    task.cancel()
                await asyncio.gather(*turn.approval_tasks, return_exceptions=True)
                del self.turns[session_id]
                turn.done.set()

    async def _prompt_command(self, session_id: str, name: str, tail: str) -> PromptResponse:
        if session_id in self.turns or session_id in self.changing:
            raise RequestError.invalid_request(
                {"message": "An ACP turn is already open; use _session/steering or wait for session/prompt to finish."}
            )
        turn = self.turns[session_id] = _Turn(None)
        try:
            data, markdown = await self._command(session_id, turn, name, tail)
            if turn.cancel_requested or self.disconnected:
                return PromptResponse(stop_reason="cancelled")
            message_id = f"inspect-{uuid4().hex}"
            for offset in range(0, len(markdown), 8192):
                if turn.cancel_requested or self.disconnected:
                    return PromptResponse(stop_reason="cancelled")
                await self.client.session_update(
                    session_id,
                    AgentMessageChunk(
                        content=TextContentBlock(type="text", text=markdown[offset : offset + 8192]),
                        message_id=message_id,
                    ),
                )
            return PromptResponse(
                stop_reason="end_turn",
                field_meta={PROFILE: {"ephemeral": True, "command": name, "data": data}},
            )
        except HarnessUiError as exc:
            raise _app_error(exc) from exc
        finally:
            del self.turns[session_id]
            turn.done.set()

    async def _command(self, session_id: str, turn: _Turn, name: str, tail: str) -> tuple[dict[str, Any], str]:
        if name == "compact":
            return await self._compact(session_id, turn, tail)
        args = tail.split(maxsplit=2) if name == "executions" else tail.split()
        if name in {"clear", "goal"}:
            detail = await self.app.get_thread(session_id)
            if name == "clear":
                if args:
                    raise RequestError.invalid_params({"message": "Usage: /clear"})
                if detail.continuation_id is not None:
                    await self.app.clear_thread_context(
                        thread_id=session_id, expected_continuation_id=detail.continuation_id
                    )
                return {}, "Cleared the saved model context."
            if args == ["cancel"] and detail.continuation_id is not None:
                detail = await self.app.cancel_thread_goal(
                    thread_id=session_id, expected_continuation_id=detail.continuation_id
                )
            goal = detail.thread.goal
            return {"goal": goal.model_dump(mode="json") if goal else None}, (
                f"Goal {goal.status}: {goal.objective}" if goal else "No saved Goal."
            )
        if name == "executions" and args and args[0] in {"cancel", "answer"}:
            if args[0] == "cancel" and len(args) == 2:
                result = await self.app.cancel_tool_execution(session_id, args[1])
            elif args[0] == "answer" and len(args) >= 3 and not self.unattended:
                execution = next(
                    (
                        entry
                        for entry in await self.app.tool_executions(session_id, kind="external", active=True, limit=100)
                        if entry.execution_id == args[1]
                    ),
                    None,
                )
                if execution is None or not isinstance(execution.external, ExternalQuestionView):
                    raise RequestError.invalid_params({"message": "Choose a pending question execution."})
                try:
                    question = AskUserQuestionRequest.model_validate(execution.external.arguments)
                    answer = validate_user_question_result(question, json.loads(args[2]))
                except ValueError as exc:
                    raise RequestError.invalid_params({"message": "Supply the question answers as JSON."}) from exc
                result = await self.app.respond_tool_execution(
                    session_id,
                    execution.execution_id,
                    ToolExecutionResponse.model_validate({"status": "succeeded", "value": answer}),
                )
            else:
                raise RequestError.invalid_params(
                    {"message": "Usage: /executions cancel id or /executions answer id JSON"}
                )
            return {"executionId": result.execution_id}, f"Updated execution {result.execution_id}."
        if name == "btw":
            question = tail
            if not question.strip() or len(question) > 32000:
                raise RequestError.invalid_params({"message": "Usage: /btw question (maximum 32000 characters)"})

            async def answer_side() -> str:
                frame = await self.app.open_side(session_id, question, fresh=True)
                if not frame.accepted or frame.side is None:
                    raise RequestError.invalid_request({"message": "The read-only side question could not start."})
                side_id = frame.side.side_id
                try:
                    async with aclosing(self.app.side_events(session_id)) as events:
                        async for event in events:
                            if (
                                not isinstance(event, SideFrame)
                                or event.side is None
                                or event.side.side_id != side_id
                                or event.side.turn_id is not None
                            ):
                                continue
                            if event.side.error:
                                raise RequestError.internal_error({"message": event.side.error})
                            return "\n".join(
                                message.text for message in event.side.messages if message.role == "assistant"
                            )
                finally:
                    await self.app.close_side(session_id, side_id)
                return ""

            return {}, (await turn.until_cancelled(answer_side(), timeout=120)) or ""
        return await self._inspection(session_id).command(name, args)

    async def _compact(self, session_id: str, turn: _Turn, instruction: str) -> tuple[dict[str, Any], str]:
        if len(instruction) > 32000:
            raise RequestError.invalid_params(
                {"message": "Compaction instructions may contain at most 32000 characters."}
            )
        session = self.sessions[session_id]

        async def authorize() -> None:
            if turn.cancel_requested or self.disconnected:
                raise RequestError.invalid_request({"message": "Compaction was cancelled."})

        async with self.app.watch_thread(root_thread_id=session_id) as watch:
            await self.app.compact_thread(
                thread_id=session_id,
                instruction=instruction,
                inbound_acp=session.scope,
                run_capabilities=self._turn_capabilities(session_id, session, turn),
                on_admitted=lambda receipt: setattr(turn, "receipt", receipt),
                authorize=authorize,
            )
            if turn.cancel_requested and not self.disconnected:
                self._request_stop(turn)
            operation = None
            try:
                operation = await self._stream(session_id, turn, watch.events)
                if operation.status is RootOperationStatus.completed:
                    return {"status": "completed"}, "Compacted the saved model context."
                if turn.cancel_requested:
                    return {}, ""
                raise RequestError.internal_error(
                    {"code": operation.failure.code if operation.failure is not None else operation.status.value}
                )
            finally:
                if not self.disconnected and operation is None and turn.receipt is not None:
                    self._request_stop(turn)
                if not self.disconnected and turn.stopping is not None:
                    await self._join_stop(turn.stopping)

    async def publish_session_setup(self, session_id: str) -> None:
        session = self.sessions.get(session_id)
        async with self._session_updates:
            if (
                self.disconnected
                or session is None
                or self.sessions.get(session_id) is not session
                or session.setup is None
            ):
                return
            await self._publish_commands(session_id, session)
            await self._publish_session_state(session_id, session)
            await self._publish_cursors(session_id, session)
            if session.restore_view:
                await self._restore_state(session_id, session)
            if (detail := session.pending_decision) is not None and not self.unattended:
                session.pending_decision = None
                observer = asyncio.create_task(self._collect_saved_decisions(session_id, session, detail))
                session.observers.add(observer)
                observer.add_done_callback(session.observers.discard)
            await self._dispatch_inputs(session_id)

    def _turn_capabilities(
        self, session_id: str, session: _Session, turn: _Turn
    ) -> tuple[AbstractCapability[AgentContext], ...]:
        capabilities: tuple[AbstractCapability[AgentContext], ...] = (
            _TurnCapability(
                turn.notifications,
                snapshot=lambda hidden: setattr(session, "exclusions", hidden),
                system=session.system,
            ),
        )
        if not self.unattended:
            capabilities += (HandleDeferredToolCalls(self._permission_handler(session_id, turn)),)
        return capabilities

    async def _saved_decision(
        self, session_id: str, turn: _Turn, request: DeferredRequestView
    ) -> DeferredResponseItem | None:
        def active() -> bool:
            return not self.disconnected and not turn.cancel_requested and self.turns.get(session_id) is turn

        if request.kind == "approval":
            answer: asyncio.Future[ToolApproved | ToolDenied] = asyncio.get_running_loop().create_future()
            call = ToolCallPart(
                request.tool_name,
                request.arguments if isinstance(request.arguments, dict) else None,
                request.request_id,
            )
            turn.approvals.add(answer)
            try:
                await self._ask_approval(session_id, turn, _Approval(call, answer, request.metadata or {}))
                if active():
                    return ApprovalDecision(
                        request_id=request.request_id, approved=isinstance(answer.result(), ToolApproved)
                    )
            finally:
                turn.approvals.discard(answer)
        elif request.tool_name == "ask_user_question" and self.interactions.form:
            try:
                question = (
                    AskUserQuestionRequest.model_validate_json(request.arguments)
                    if isinstance(request.arguments, str)
                    else AskUserQuestionRequest.model_validate(request.arguments)
                )
                value = await turn.until_cancelled(
                    self.interactions.ask_questions(
                        self.client, session_id, request.request_id, question, active=active
                    ),
                    timeout=300,
                )
                if value is not None and active():
                    return ExternalToolResult.model_validate({"request_id": request.request_id, "result": value})
            except (ValidationError, TimeoutError, ConnectionError, RequestError):
                pass
        return None

    async def _collect_saved_decisions(self, session_id: str, session: _Session, detail: ThreadDetail) -> None:
        if (
            self.unattended
            or self.disconnected
            or self.sessions.get(session_id) is not session
            or detail.continuation_id is None
        ):
            return
        try:
            with self._claim(session_id):
                turn = self.turns[session_id] = _Turn(None)
            try:
                result = await asyncio.gather(
                    *(self._saved_decision(session_id, turn, req) for req in detail.deferred_requests)
                )
                if all(item is not None for item in result) and not turn.cancel_requested and not self.disconnected:
                    await self._resume_decisions(
                        session_id,
                        session,
                        turn,
                        ThreadDeferredResponse(
                            expected_continuation_id=detail.continuation_id,
                            responses=tuple(item for item in result if item is not None),
                        ),
                    )
            finally:
                del self.turns[session_id]
                turn.done.set()
        except (HarnessUiError, RequestError, ConnectionError, ValidationError):
            # Preserve the selected checkpoint on stale responses and remain available for an explicit retry.
            return

    async def _resume_decisions(
        self, session_id: str, session: _Session, turn: _Turn, response: ThreadDeferredResponse
    ) -> RootOperationView:
        async def authorize() -> None:
            if turn.cancel_requested or self.disconnected:
                raise RequestError.invalid_request({"message": "The decision response was cancelled."})

        async with self.app.watch_thread(root_thread_id=session_id) as watch:
            await self.app.respond_thread(
                thread_id=session_id,
                response=response,
                model_overrides=session.override,
                inbound_acp=session.scope,
                run_capabilities=self._turn_capabilities(session_id, session, turn),
                on_admitted=lambda receipt: setattr(turn, "receipt", receipt),
                authorize=authorize,
            )
            if turn.cancel_requested and not self.disconnected:
                self._request_stop(turn)
            try:
                return await self._stream(session_id, turn, watch.events)
            finally:
                if not self.disconnected and not turn.done.is_set() and turn.receipt is not None:
                    operation = await self.app.get_root_operation(turn.receipt.receipt_id)
                    if operation.status in {RootOperationStatus.preparing, RootOperationStatus.running}:
                        self._request_stop(turn)
                if turn.stopping is not None and not self.disconnected:
                    await self._join_stop(turn.stopping)
                for job in tuple(turn.approval_tasks):
                    job.cancel()
                await asyncio.gather(*turn.approval_tasks, return_exceptions=True)

    async def _restore_state(self, session_id: str, session: _Session) -> None:
        tasks = (await self.app.thread_work(thread_id=session_id, include=("tasks",))).tasks.page
        if tasks is not None and tasks.tasks:
            session.plan = {task.task_id: _plan_entry(task.task_id, task.subject, task.status) for task in tasks.tasks}
            await self.client.session_update(session_id, AgentPlanUpdate(entries=list(session.plan.values())))
        detail = await self.app.get_thread(session_id)
        if detail.thread.configuration.agent_source.kind == "acp_agent":
            with suppress(StoreConflictError):
                if (plan := await self._saved_peer_plan(session_id, detail.continuation_id)) is not None:
                    await self.client.session_update(session_id, plan)
        usage = usage_data(await self.app.thread_usage(thread_id=session_id))
        await self._publish_usage(
            session_id,
            _Turn(None, peer_cost=detail.peer_reported_session_cost),
            await self.app.context_usage(session_id),
            usage,
            None,
        )

    async def watch_session_info(self) -> None:
        recover = False
        while not self.disconnected:
            try:
                async with self.app.summary_events() as subscription:
                    if recover:
                        # Retain hints published while the recovery reads are in flight.
                        for session_id in tuple(self.sessions):
                            await _finish_read_on_cancel(self._dispatch_inputs(session_id))
                            await _finish_read_on_cancel(self._refresh_session(session_id))
                        recover = False
                    async for event in subscription:
                        if event.thread_id is not None and event.thread_id in self.sessions:
                            if event.kind in {"thread", "root_operation", "child_execution", "tool_execution"}:
                                await _finish_read_on_cancel(self._dispatch_inputs(event.thread_id))
                            if event.kind == "acp_background_ready" and event.execution_id is not None:
                                await self._background_notice(event.thread_id, event.execution_id)
                            if event.kind in {"thread", "acp_options", "acp_commands", "acp_catalog_reset"}:
                                await _finish_read_on_cancel(self._refresh_session(event.thread_id))
                        elif event.kind in {"configuration", "acp_catalog_reset"}:
                            for session_id in tuple(self.sessions):
                                await _finish_read_on_cancel(self._refresh_session(session_id))
            except LivePresentationError:
                recover = True
            except ConnectionError:
                break
            else:
                break

    async def _background_notice(self, session_id: str, execution_id: str) -> None:
        session = self.sessions.get(session_id)
        if (
            session is None
            or self.disconnected
            or not self.client_supports_notices
            or execution_id in session.background_notices
        ):
            return
        if len(session.background_notices) == 128:
            del session.background_notices[next(iter(session.background_notices))]
        session.background_notices[execution_id] = None
        await self.client.session_update(
            session_id,
            schema.SessionUpdateNotice(
                severity="info",
                title="Background result available",
                description="The next prompt can collect this result.",
                field_meta={PROFILE: {"executionId": execution_id}},
            ),
        )

    async def _session_snapshot(self, session_id: str):
        return (await self.app.get_thread(session_id)).thread, await self._model_options(session_id)

    async def _saved_peer_plan(self, session_id: str, continuation_id: str | None) -> AgentPlanUpdate | None:
        if continuation_id is None:
            return None
        cursor = None
        while True:
            page = await self.app.get_thread_transcript(
                thread_id=session_id, expected_continuation_id=continuation_id, cursor=cursor, limit=100
            )
            for entry in reversed(page.entries):
                for part in reversed(entry.parts):
                    meta = part.metadata.model_extra or {}
                    if (
                        meta.get("a13n.acp.observation") == "a13n.acp.plan"
                        and meta.get("a13n.acp.scope") is None
                        and isinstance(value := part.value, dict)
                        and value.get("type") == "items"
                        and not value.get("planId")
                    ):
                        with suppress(ValidationError):
                            return _bounded_peer_plan(value)
            cursor = page.next_cursor
            if cursor is None:
                return None

    async def _refresh_session(self, session_id: str) -> None:
        session = self.sessions.get(session_id)
        if self.disconnected or session is None:
            return
        if session.setup is not None:
            # Coalesce hints until the SDK has sent the setup response and commands.
            session.dirty = True
            return
        async with self._session_updates:
            await self._publish_session_state(session_id, session)
            await self._publish_commands(session_id, session)

    async def _publish_commands(self, session_id: str, session: _Session) -> None:
        if self.disconnected or self.sessions.get(session_id) is not session:
            return
        commands = {item.name: item for item in available_commands()} if self.slash_commands else {}
        try:
            catalog = await self.app.skill_catalog(thread_id=session_id, environment=session.environment)
            peer = await self.app.cached_inbound_acp_commands(session_id, session.scope)
        except HarnessUiError:
            return
        if not commands and not peer and session.commands is None:
            return
        for item in catalog.items if self.slash_commands else ():
            commands.setdefault(item.name, schema.AvailableCommand(name=item.name, description=item.description[:1024]))
        for item in peer:
            commands.setdefault(
                item.name,
                schema.AvailableCommand(
                    name=item.name,
                    description=item.description[:1024],
                    input=schema.AvailableCommandInput(schema.UnstructuredCommandInput(hint=item.hint[:256]))
                    if item.hint
                    else None,
                ),
            )
        updated = list(commands.values())
        if session.commands != updated and not self.disconnected and self.sessions.get(session_id) is session:
            await self.client.session_update(session_id, AvailableCommandsUpdate(available_commands=updated))
            session.commands = updated

    async def _publish_session_state(self, session_id: str, session: _Session) -> None:
        if self.disconnected or self.sessions.get(session_id) is not session:
            return
        info = session.setup
        selection = None
        while info is None or session.dirty:
            session.dirty = False
            try:
                thread, selection = await _finish_read_on_cancel(self._session_snapshot(session_id))
            except HarnessUiError:
                # Discard stale setup data; later summary hints must still be able to refresh.
                session.setup = None
                return
            if self.disconnected or self.sessions.get(session_id) is not session:
                return
            info = SessionInfoUpdate(title=thread.title, updated_at=thread.updated_at.isoformat())
        if session.setup is not None or session.title != info.title or session.updated_at != info.updated_at:
            session.setup = None
            await self.client.session_update(session_id, info)
            session.title = info.title
            session.updated_at = info.updated_at
        if selection is not None and not self.disconnected and self.sessions.get(session_id) is session:
            if thread.configuration.agent_source.kind == "acp_agent":
                session.peer = await self.app.cached_inbound_acp_options(session_id, session.scope)
            else:
                session.peer = ()
            if self.sessions.get(session_id) is not session:
                return
            options = await self._config_options(thread.configuration, session=session, model=selection)
            await self._publish_options(session_id, session, options)

    async def _publish_options(self, session_id: str, session: _Session, options: list[ConfigOption]) -> None:
        if session.options != options and not self.disconnected and self.sessions.get(session_id) is session:
            session.options = options
            await self.client.session_update(session_id, ConfigOptionUpdate(config_options=options))

    async def _dispatch_inputs(self, session_id: str) -> None:
        session = self.sessions.get(session_id)
        if self.unattended or self.disconnected or session is None:
            return
        for request in await self.app.mcp_input_requests(session_id):
            if request.state != "pending" or request.request_id in session.requests or request.run_id is None:
                continue
            turn = self.turns.get(session_id) if request.thread_id == session_id else None
            if request.thread_id == session_id and turn is None:
                continue
            # The App has already limited this list to the root and its descendants.
            session.requests.add(request.request_id)
            task = asyncio.create_task(self._dispatch_input(session_id, session, turn, request))
            session.observers.add(task)
            task.add_done_callback(session.observers.discard)
        if self.interactions.form:
            for execution in await self.app.tool_executions(session_id, kind="external", active=True, limit=100):
                external = execution.external
                if (
                    not isinstance(external, ExternalQuestionView)
                    or not external.awaiting_response
                    or execution.execution_id in session.questions
                ):
                    continue
                session.questions.add(execution.execution_id)
                task = asyncio.create_task(
                    self._dispatch_question(
                        session_id, session, execution.execution_id, execution.tool_call_id, external.arguments
                    )
                )
                session.observers.add(task)
                task.add_done_callback(session.observers.discard)

    async def _dispatch_input(
        self, session_id: str, session: _Session, turn: _Turn | None, request: McpInputRequestView
    ) -> None:
        def active() -> bool:
            return (
                not self.disconnected
                and self.sessions.get(session_id) is session
                and (turn is None or (self.turns.get(session_id) is turn and not turn.cancel_requested))
            )

        def before_resolve() -> None:
            if not active():
                raise HarnessUiError("The ACP input is no longer active.", code="mcp_input_stale")

        try:
            response = await self.interactions.respond(self.client, session_id, request, active=active)
            if active():
                try:
                    await self.app.respond_mcp_input(
                        session_id, request.request_id, response, before_resolve=before_resolve
                    )
                except HarnessUiError as exc:
                    # Invalid client responses must not leave the tool waiting for the full deadline.
                    if exc.code == "mcp_input_invalid":
                        with suppress(HarnessUiError):
                            await self.app.respond_mcp_input(
                                session_id,
                                request.request_id,
                                McpInputResponse(action="cancel"),
                                before_resolve=before_resolve,
                            )
        finally:
            session.requests.discard(request.request_id)

    async def _dispatch_question(
        self, session_id: str, session: _Session, execution_id: str, tool_call_id: str, request: AskUserQuestionRequest
    ) -> None:
        def active() -> bool:
            return not self.disconnected and self.sessions.get(session_id) is session

        try:
            async with asyncio.timeout(300):
                answer = await self.interactions.ask_questions(
                    self.client, session_id, tool_call_id, request, active=active
                )
        except TimeoutError:
            answer = None
        try:
            if active() and answer is not None:
                await self.app.respond_tool_execution(
                    session_id,
                    execution_id,
                    ToolExecutionResponse.model_validate({"status": "succeeded", "value": answer}),
                )
        except HarnessUiError:
            pass
        # Do not reissue a declined asynchronous question. It remains available to inspect and answer explicitly.

    def _permission_handler(self, session_id: str, turn: _Turn):
        def active() -> bool:
            return not self.disconnected and not turn.cancel_requested and self.turns.get(session_id) is turn

        async def approve(call: ToolCallPart, metadata: dict[str, Any]) -> ToolApproved | ToolDenied:
            if not active():
                return ToolDenied()
            answer: asyncio.Future[ToolApproved | ToolDenied] = asyncio.get_running_loop().create_future()
            turn.approvals.add(answer)
            turn.notifications.put_nowait(_Approval(call, answer, metadata))
            try:
                return await answer
            finally:
                turn.approvals.discard(answer)

        async def ask(call: ToolCallPart) -> dict[str, object] | ToolFailed:
            if call.tool_name != "ask_user_question" or not self.interactions.form or not active():
                return ToolFailed("Client cannot answer this tool input request.")
            try:
                request = AskUserQuestionRequest.model_validate(_call_args(call))
                async with asyncio.timeout(300):
                    answer = await self.interactions.ask_questions(
                        self.client, session_id, call.tool_call_id, request, active=active
                    )
                if answer is not None:
                    return answer
            except (TimeoutError, ValidationError):
                pass
            return ToolFailed("The client did not answer the question.")

        async def handle(ctx: RunContext[AgentContext], requests: DeferredToolRequests) -> DeferredToolResults:
            approvals = asyncio.gather(
                *(approve(call, requests.metadata.get(call.tool_call_id, {})) for call in requests.approvals)
            )
            calls = asyncio.gather(*(ask(call) for call in requests.calls))
            try:
                decisions, answers = await asyncio.gather(approvals, calls)
            finally:
                approvals.cancel()
                calls.cancel()
            return DeferredToolResults(
                approvals={
                    call.tool_call_id: decision if active() else ToolDenied()
                    for call, decision in zip(requests.approvals, decisions, strict=True)
                },
                calls={
                    call.tool_call_id: answer if active() else ToolFailed("Prompt cancelled.")
                    for call, answer in zip(requests.calls, answers, strict=True)
                },
            )

        return handle

    async def _ask_approval(self, session_id: str, turn: _Turn, request: _Approval) -> None:
        if request.answer.done() or turn.cancel_requested:
            return
        call = request.call
        answer: ToolApproved | ToolDenied = ToolDenied()

        async def ask() -> ToolApproved | ToolDenied:
            if turn.cancel_requested:
                return ToolDenied()
            session = self.sessions[session_id]
            key = (tool.tool_id or call.tool_name, call.tool_name)
            reviewed = "toolReview" in metadata
            if not reviewed and key in session.permission_rules:
                return ToolApproved() if session.permission_rules[key] else ToolDenied()
            options = [
                PermissionOption(option_id="allow-once", name="Allow once", kind="allow_once"),
                PermissionOption(option_id="reject-once", name="Reject once", kind="reject_once"),
            ]
            if not reviewed:
                options.extend(
                    (
                        PermissionOption(option_id="allow-always", name="Allow for this session", kind="allow_always"),
                        PermissionOption(
                            option_id="reject-always", name="Reject for this session", kind="reject_always"
                        ),
                    )
                )
            response = await asyncio.wait_for(
                self.client.request_permission(session_id, tool.approval(metadata), options), timeout=300
            )
            outcome = response.outcome
            if not turn.cancel_requested and not self.disconnected and outcome.outcome == "selected":
                if not reviewed and outcome.option_id in {"allow-always", "reject-always"}:
                    session.permission_rules[key] = outcome.option_id == "allow-always"
                if outcome.option_id == "allow-once" or (not reviewed and outcome.option_id == "allow-always"):
                    return ToolApproved()
            return ToolDenied()

        try:
            # Publish the start before the approval, even if the live event is still queued.
            tool = await self._tool(session_id, turn, call.tool_call_id, call.tool_name)
            tool.argument(_call_args(call))
            metadata: dict[str, Any] = {}
            if isinstance(review := request.metadata.get("a13n.harness.tool-review"), dict):
                metadata["toolReview"], _ = json_preview(
                    {key: review[key] for key in ("risk", "reason") if key in review}
                )
            if (presentation := request.metadata.get(APPROVAL_PRESENTATION_KEY)) is not None:
                with suppress(ValidationError):
                    view = ApprovalPresentation.model_validate(presentation)
                    tool.tool_id = view.tool_id or tool.tool_id
                    metadata["approvalPresentation"] = view.model_dump(mode="json", exclude_none=True)
            await self._send_tool(session_id, tool)
            if turn.cancel_requested:
                return
            pending = asyncio.create_task(ask())
            try:
                ready, _ = await asyncio.wait((pending, request.answer), return_when=asyncio.FIRST_COMPLETED)
                if pending in ready:
                    answer = pending.result()
            finally:
                if not pending.done():
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        except (ConnectionError, RequestError, TimeoutError):
            pass
        finally:
            if not request.answer.done():
                request.answer.set_result(answer)

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        turn = self.turns.get(session_id)
        if turn is None or self.disconnected:
            return
        if turn.receipt is None:
            turn.cancel()
        else:
            self._request_stop(turn)

    def _request_stop(self, turn: _Turn) -> asyncio.Task[None]:
        assert turn.receipt is not None
        turn.cancel()
        if turn.stopping is None:
            turn.stopping = asyncio.create_task(self._stop_run(turn.receipt.receipt_id))
        return turn.stopping

    async def _stop_run(self, receipt_id: str) -> None:
        try:
            await self.app.cancel_root_operation(receipt_id)
        finally:
            if not self.disconnected:
                await self.app.wait_root_operation(receipt_id)

    async def _join_stop(self, stopping: asyncio.Task[None]) -> None:
        # Keep the reservation until the stop joins while the session is live,
        # even when JSON-RPC cancellation arrives repeatedly.
        cancelled = False
        while not stopping.done() and not self.disconnected:
            try:
                await asyncio.shield(stopping)
            except asyncio.CancelledError:
                cancelled = True
        if self.disconnected:
            return
        stopping.result()
        if cancelled:
            raise asyncio.CancelledError

    def _inspection(self, session_id: str) -> AcpInspection:
        session = self.sessions[session_id]
        return AcpInspection(
            self.app,
            session_id,
            environment=session.environment,
            servers=session.servers,
            omitted_servers=session.meta[PROFILE]["omittedMcpServers"] if session.meta else [],
            tool_exclusions=session.exclusions,
        )

    async def _creation_configuration(
        self, directory: Path, defaults: RootThreadDefaults
    ) -> ResolvedThreadConfiguration | None:
        source = await self.app.current_configuration()
        configuration = self.app.cwd_session_configuration(source, directory, defaults) if source else None
        if configuration is None and defaults.agent_id is not None:
            raise RequestError.invalid_params({"message": "The selected Agent is unavailable."})
        if configuration is not None:
            _check_agent_environment(configuration.agent_source.id, configuration.environment_profile_id)
        return configuration

    async def _agent_ready(self, configuration: ResolvedThreadConfiguration | None) -> bool:
        if configuration is None:
            return False
        if configuration.agent_source.kind == "acp_agent":
            return True
        return (await self._native_options(configuration)).default is not None

    async def _native_options(
        self, configuration: ResolvedThreadConfiguration | ThreadConfigurationView | None
    ) -> ModelOptions:
        source = await self.app.current_configuration()
        if source is None or (configuration is not None and configuration.agent_source.kind != "agent"):
            return ModelOptions(None)
        agent = source.agents.get(configuration.agent_source.id) if configuration is not None else None
        return ModelOptions(
            source,
            agent.model if agent else None,
            configuration.model_controls if configuration else ModelControlSelection(),
            configuration.default_model_id if configuration else None,
        )

    async def _model_options(self, session_id: str) -> ModelOptions:
        inspection = await self.app.inspect_thread_configuration(session_id)
        return await self._native_options(inspection.next_run.configuration)

    async def _config_options(
        self,
        configuration: ResolvedThreadConfiguration | ThreadConfigurationView | None,
        *,
        session: _Session | None = None,
        model: ModelOptions | None = None,
        peer: tuple[AcpOption, ...] = (),
    ) -> list[ConfigOption]:
        source = await self.app.current_configuration()
        if source is None:
            return []
        agent_id = configuration.agent_source.id if configuration else None
        profile_id = configuration.environment_profile_id if configuration else None
        result: list[ConfigOption] = []
        for option in (
            host_option(
                AGENT, "Agent", agent_id, {key: item.name for key, item in (source.agents | source.acp_agents).items()}
            ),
            host_option(
                ENVIRONMENT,
                "Environment",
                profile_id,
                {
                    profile.profile_id: profile.name
                    for profile in await self.app.environment_profiles()
                    if configuration is None
                    or configuration.agent_source.kind != "acp_agent"
                    or profile.profile_id == FULL_CONTROL_PROFILE_ID
                },
            ),
        ):
            if option is not None:
                result.append(option)
        if configuration is not None and configuration.agent_source.kind == "acp_agent":
            result.extend(peer_options(session.peer if session is not None else peer))
        else:
            model = model or await self._native_options(configuration)
            result.extend(model.render(session.override if session is not None else None))
        return result

    async def session_options(
        self, cwd: str, additional_directories: list[str] | None = None, session_id: str | None = None, **kwargs: Any
    ) -> SessionOptionsResponse:
        self._require_initialized()
        roots = _roots(cwd, additional_directories)
        peer: tuple[AcpOption, ...] = ()
        session: _Session | None = None
        try:
            if session_id is not None:
                detail = await self._saved(session_id)
                _match_cwd(detail.thread, roots[0])
                configuration = detail.thread.configuration
                opened = self.sessions.get(session_id)
                if opened is not None and roots != opened.roots:
                    opened = None
                if configuration.agent_source.kind == "acp_agent":
                    scope = (
                        opened.scope
                        if opened is not None
                        else InboundAcpScope(
                            EnvironmentSelectionPatch(local_roots=roots, default_environment="workspace")
                        )
                    )
                    peer = await self.app.cached_inbound_acp_options(session_id, scope)
                elif configuration.agent_source.kind == "agent":
                    session = opened
            else:
                configuration = await self._creation_configuration(
                    Path(roots[0]), replace(self.defaults, local_roots=roots, default_environment="workspace")
                )
            options = await self._config_options(configuration, session=session, peer=peer)
        except HarnessUiError as exc:
            raise _app_error(exc) from exc
        external = configuration is not None and configuration.agent_source.kind == "acp_agent"
        return SessionOptionsResponse(
            config_options=options,
            field_meta={PROFILE: {"peerOptionsKnown": bool(peer)}} if external else None,
        )

    async def _write_configuration(self, thread: ThreadSummary, patch: ThreadConfigurationPatch) -> ThreadSummary:
        _check_agent_environment(
            patch.agent_id or thread.configuration.agent_source.id,
            patch.environment_profile_id or thread.configuration.environment_profile_id,
        )
        return await self.app.patch_thread_configuration(
            thread_id=thread.thread_id,
            mutation=ThreadConfigurationMutationInput(expected_version=thread.configuration.version, patch=patch),
        )

    async def _write_peer_option(
        self, session_id: str, session: _Session, config_id: str, value: str | bool
    ) -> tuple[AcpOption, ...]:
        item = next((item for item in session.peer if peer_option_id(item.id) == config_id), None)
        if item is None:
            raise RequestError.invalid_params({"message": "Unknown peer configuration option."})
        return await self.app.prepare_inbound_acp(session_id, session.scope, AcpOptionChange(id=item.id, value=value))

    async def set_config_option(
        self, session_id: str, config_id: str, value: str | bool, **kwargs: Any
    ) -> SetSessionConfigOptionResponse:
        self._require_session(session_id)
        with self._claim(session_id):
            session = self.sessions[session_id]
            thread = (await self._saved(session_id)).thread
            try:
                if config_id in {AGENT, ENVIRONMENT}:
                    if not isinstance(value, str) or value == "unknown":
                        raise RequestError.invalid_params({"message": "Supply a configured resource ID."})
                    patch = (
                        ThreadConfigurationPatch(
                            agent_id=value, default_model_id=None, model_controls=ModelControlSelection()
                        )
                        if config_id == AGENT
                        else ThreadConfigurationPatch(environment_profile_id=value)
                    )
                    thread = await self._write_configuration(thread, patch)
                    if config_id == AGENT:
                        session.override = AcpRunModelOverrides()
                    session.peer = ()
                    session.exclusions = None
                    try:
                        if thread.configuration.agent_source.kind == "acp_agent":
                            session.peer = await self.app.prepare_inbound_acp(session_id, session.scope)
                    except HarnessUiError:
                        await self._publish_options(
                            session_id, session, await self._config_options(thread.configuration, session=session)
                        )
                        await self._publish_commands(session_id, session)
                        raise
                elif thread.configuration.agent_source.kind == "acp_agent":
                    session.peer = await self._write_peer_option(session_id, session, config_id, value)
                else:
                    if isinstance(value, bool):
                        if config_id != "fast":
                            raise RequestError.invalid_params({"message": "The option requires a string value."})
                        value = "on" if value else "off"
                    model = await self._model_options(session_id)
                    selected = model.select(session.override, config_id, value)
                    controls = ModelControlSelection.model_validate(
                        model.controls(selected).model_dump(include={"thinking", "fast", "reasoning_mode"})
                    )
                    patch = ThreadConfigurationPatch(model_controls=controls)
                    if "model_id" in selected.model_fields_set:
                        patch = ThreadConfigurationPatch(default_model_id=selected.model_id, model_controls=controls)
                    thread = await self._write_configuration(thread, patch)
                    session.override = AcpRunModelOverrides()
                updated = await self._config_options(thread.configuration, session=session)
            except HarnessUiError as exc:
                raise _app_error(exc) from exc
            session.exclusions = None
            await self._publish_options(session_id, session, updated)
            if config_id == AGENT:
                await self._publish_commands(session_id, session)
            return SetSessionConfigOptionResponse(config_options=updated)

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "a13n/inspect":
            session_id = _identifier(params.get("sessionId"))
            self._require_session(session_id)
            try:
                return await self._inspection(session_id).inspect(params)
            except HarnessUiError as exc:
                raise _app_error(exc) from exc
        if method == "a13n/respond":
            session_id = _identifier(params.get("sessionId"))
            self._require_session(session_id)
            if self.unattended:
                raise RequestError.invalid_request({"message": "Unattended ACP cannot settle interactive decisions."})
            try:
                response = ThreadDeferredResponse.model_validate(params.get("response"))
            except ValidationError as exc:
                raise RequestError.invalid_params(
                    {"message": "Supply the selected continuation and its decision responses."}
                ) from exc
            with self._claim(session_id):
                turn = self.turns[session_id] = _Turn(None)
            try:
                outcome = await self._resume_decisions(session_id, self.sessions[session_id], turn, response)
                return {"status": outcome.status.value}
            except HarnessUiError as exc:
                raise _app_error(exc) from exc
            finally:
                del self.turns[session_id]
                turn.done.set()
        if method == "session/steering":
            return await self._standard_steer(params)
        if method != "a13n/steer":
            raise RequestError.method_not_found(f"_{method}")
        session_id = _identifier(params.get("sessionId"))
        self._require_session(session_id)
        turn_id = _identifier(params.get("turnId"))
        input_id = _identifier(params.get("inputId"))
        if "prompt" in params and "text" not in params:
            message = _steering_input(params["prompt"])
        elif "prompt" not in params and isinstance(text := params.get("text"), str) and text.strip():
            message = ComposerInput(parts=(text,))
        else:
            raise RequestError.invalid_params({"message": "Supply either nonempty text or ACP prompt blocks."})
        turn = self.turns.get(session_id)
        if turn is None or turn.turn_id != turn_id or turn.cancel_requested or turn.receipt is None:
            return {"delivery": "not_delivered"}
        try:
            delivery = await self.app.steer_root_operation_strict(
                turn.receipt.receipt_id,
                input_id=input_id,
                message=message,
                skill_references=await self._skill_references(session_id, message),
            )
        except HarnessUiError:
            return {"delivery": "unknown"}
        return {"delivery": delivery}

    async def _skill_references(self, session_id: str, message: ComposerInput) -> tuple[SkillReference, ...]:
        names = {
            token[0]
            for part in message.parts
            if isinstance(part, str)
            for token in (*skill_tokens(part), leading_slash_skill_token(part))
            if token is not None
        }
        if not names:
            return ()
        catalog = await self.app.skill_catalog(thread_id=session_id, environment=self.sessions[session_id].environment)
        return tuple(
            SkillReference(catalog_id=catalog.catalog_id, item_id=item.item_id, name=item.name)
            for item in catalog.items
            if item.name in names
        )

    async def _standard_steer(self, params: dict[str, Any]) -> dict[str, Any]:
        session_id = _identifier(params.get("sessionId"))
        self._require_session(session_id)
        message = _steering_input(params.get("prompt"))
        turn = self.turns.get(session_id)
        if turn is None or turn.cancel_requested or turn.receipt is None:
            return {"outcome": "promptRequired"}
        try:
            delivery = await self.app.steer_root_operation_strict(
                turn.receipt.receipt_id,
                input_id=uuid4().hex,
                message=message,
                skill_references=await self._skill_references(session_id, message),
                notify=False,
            )
        except HarnessUiError as exc:
            raise _app_error(exc) from exc
        if delivery == "unknown":
            raise RequestError.internal_error({"message": "Steering delivery could not be established."})
        return {"outcome": "injected" if delivery == "accepted" else "promptRequired"}

    async def _stream(self, session_id: str, turn: _Turn, events: LiveSubscription) -> RootOperationView:
        assert turn.receipt is not None
        done = asyncio.create_task(self.app.wait_root_operation(turn.receipt.receipt_id))
        receive = asyncio.create_task(events.receive())
        notify = asyncio.create_task(turn.notifications.get())
        try:
            while True:
                ready, _ = await asyncio.wait((done, receive, notify), return_when=asyncio.FIRST_COMPLETED)
                if done in ready:
                    # Fence pending readers before the awaits below so they
                    # cannot consume any entries from the terminal drain.
                    for reader in (receive, notify):
                        if not reader.done():
                            reader.cancel()
                notice = notify.result() if notify in ready else None
                if isinstance(notice, _ToolRunning):
                    await self._notify(session_id, turn, notice)
                if receive in ready:
                    await self._update(session_id, receive.result())
                if notice is not None and not isinstance(notice, _ToolRunning):
                    await self._notify(session_id, turn, notice)
                if done in ready:
                    break
                if receive in ready:
                    receive = asyncio.create_task(events.receive())
                if notify in ready:
                    notify = asyncio.create_task(turn.notifications.get())
            for event in events.drain_pending():
                await self._update(session_id, event)
            while not turn.notifications.empty():
                await self._notify(session_id, turn, turn.notifications.get_nowait())
            return done.result()
        finally:
            # These are observer tasks. The prompt still owns stopping the Run.
            for task in (done, receive, notify):
                if not task.done():
                    task.cancel()
            await asyncio.gather(done, receive, notify, return_exceptions=True)

    async def _notify(self, session_id: str, turn: _Turn, update: _TurnNotice) -> None:
        if isinstance(update, _Approval):
            task = asyncio.create_task(self._ask_approval(session_id, turn, update))
            turn.approval_tasks.add(task)
            task.add_done_callback(turn.approval_tasks.discard)
        elif isinstance(update, _ToolRunning):
            call = update.call
            tool = await self._tool(session_id, turn, call.tool_call_id, call.tool_name)
            if tool.status == "pending":
                tool.tool_id = update.tool_id or tool.tool_id
                tool.argument(_call_args(call))
                if not tool.sent:
                    await self._send_tool(session_id, tool)
                tool.status = "in_progress"
                await self._send_tool(session_id, tool)
        elif isinstance(update, str):
            params = {"sessionId": session_id, "inputId": update}
            if turn.turn_id is not None:
                params["turnId"] = turn.turn_id
            await self.client.ext_notification("a13n/input_accepted", params)
        else:
            await self.client.session_update(session_id, update)

    async def _tool(self, session_id: str, turn: _Turn, call_id: str, name: str) -> AcpTool:
        if (tool := turn.tools.get((session_id, call_id))) is None:
            if turn.receipt is not None and session_id in self.sessions and not turn.path_root_checked:
                capture = await self.app.inspect_operation_configuration(turn.receipt.receipt_id)
                if capture is not None:
                    turn.path_root_checked = True
                    if (
                        capture.environment_adapter in {"a13n.native-project-root", "a13n.local-envd-project-root"}
                        and not capture.environment_bindings
                    ):
                        roots = self.sessions[session_id].roots
                        turn.path_roots = dict(zip(local_root_aliases(roots), map(Path, roots), strict=True))
            tool = turn.tools[session_id, call_id] = AcpTool(
                call_id,
                name,
                turn.path_roots if session_id in self.sessions else {},
            )
        return tool

    async def _send_tool(self, session_id: str, tool: AcpTool, *, metadata: dict[str, Any] | None = None) -> None:
        if tool.sent:
            await self.client.session_update(session_id, ToolCallProgress(**tool.fields(metadata=metadata)))
        else:
            await self.client.session_update(session_id, tool.start(metadata=metadata))
            tool.sent = True

    async def _update(self, session_id: str, event: LiveEvent) -> None:
        turn = self.turns[session_id]
        turn.cursor = LiveCursor(epoch=event.epoch, sequence=event.sequence)
        assert turn.receipt is not None
        if turn.run_id is None:
            turn.run_id = (await self.app.get_root_operation(turn.receipt.receipt_id)).run_id
        if event.run_kind == "child":
            await self._async_child_update(session_id, turn, event)
            return
        if event.run_id != turn.run_id:
            return
        payload = event.payload or {}
        if event.event_type == "CUSTOM" and payload.get("name") == "a13n.display.reset":
            raise RequestError.internal_error({"code": "live_display_reset"})
        if event.payload_omitted:
            raise RequestError.internal_error({"code": "live_payload_omitted"})
        await self._scoped_update(session_id, turn, event, payload)

    async def _scoped_update(self, session_id: str, turn: _Turn, event: LiveEvent, payload: dict[str, Any]) -> None:
        if isinstance(peer_id := payload.get("acpSessionId"), str):
            if self.client_supports_subagents:
                child = await self._peer_child(session_id, turn, peer_id)
                if child is not None and not child.finished:
                    await self._project_update(child.session_id, turn, event, payload)
            return
        child_run = payload.get("subagentRunId")
        if isinstance(child_run, str) and event.event_type == "SUBAGENT_STARTED":
            parent_run = payload.get("parentSubagentRunId")
            parent = turn.children.get(parent_run) if isinstance(parent_run, str) else None
            if parent_run is not None and parent is None:
                return
            parent_session = parent.session_id if parent is not None else session_id
            title = payload.get("name")
            child = _AcpChild(
                f"inline-{uuid4().hex}", parent_session, title if isinstance(title, str) else None, child_run
            )
            turn.children[child_run] = child
            call_id = payload.get("parentToolCallId")
            tool = turn.tools.get((parent_session, call_id)) if isinstance(call_id, str) else None
            await self._announce_child(child, tool)
            return
        if isinstance(child_run, str):
            if not self.client_supports_subagents or (child := turn.children.get(child_run)) is None or child.finished:
                return
            if event.event_type in {"SUBAGENT_FINISHED", "SUBAGENT_ERROR"}:
                await self._finish_child(
                    turn, child, "succeeded" if event.event_type == "SUBAGENT_FINISHED" else "failed"
                )
                return
            session_id = child.session_id
        await self._project_update(session_id, turn, event, payload)

    async def _announce_child(self, child: _AcpChild, tool: AcpTool | None) -> None:
        if self.client_supports_subagents:
            await self.client.session_update(
                child.parent_session_id,
                SessionUpdateSubagentUpdate(
                    session_id=child.session_id,
                    title=child.title,
                    state=StateUpdate1(),
                    field_meta={
                        PROFILE: {
                            "childRunId": child.run_id,
                            "childThreadId": child.thread_id,
                            "subagentExecutionId": child.execution_id,
                        }
                    },
                ),
            )
        if tool is not None:
            tool.child_session_id = child.session_id
            tool.subagent_execution_id = child.execution_id
            tool.link_child = self.client_supports_subagents
            await self._send_tool(child.parent_session_id, tool)

    async def _finish_child(self, turn: _Turn, child: _AcpChild, outcome: str) -> None:
        child.finished = True
        for (session_id, _), tool in tuple(turn.tools.items()):
            if session_id == child.session_id and tool.status in {"pending", "in_progress"}:
                tool.finish(None, outcome="interrupted")
                await self._send_tool(session_id, tool)
        state = (
            StateUpdate210()
            if outcome == "succeeded"
            else StateUpdate214()
            if outcome == "cancelled"
            else StateUpdate217()
        )
        await self.client.session_update(
            child.parent_session_id,
            SessionUpdateSubagentUpdate(
                session_id=child.session_id,
                state=state,
                field_meta={
                    PROFILE: {
                        "outcome": outcome,
                        "childRunId": child.run_id,
                        "subagentExecutionId": child.execution_id,
                    }
                },
            ),
        )

    async def _async_child_update(self, session_id: str, turn: _Turn, event: LiveEvent) -> None:
        origin, execution_id = event.child_origin, event.execution_id
        if origin is None or execution_id is None or event.root_thread_id != session_id:
            return
        child = turn.children.get(execution_id)
        if child is None:
            parent_run = origin.parent_run_id
            parent = next((child for child in turn.children.values() if child.run_id == parent_run), None)
            if parent_run != turn.run_id and parent is None:
                return
            parent_session = parent.session_id if parent is not None else session_id
            tool = None
            if origin.tool_call_id is not None and origin.tool_name is not None:
                tool = await self._tool(parent_session, turn, origin.tool_call_id, origin.tool_name)
            view = await _finish_read_on_cancel(
                self.app.query_child_executions(
                    parent_thread_id=event.parent_thread_id or session_id,
                    execution_id=execution_id,
                )
            )
            title = view.executions[0].subagent_name if view.executions else None
            child = _AcpChild(
                f"child-{execution_id}", parent_session, title, event.run_id, execution_id, event.thread_id
            )
            turn.children[execution_id] = child
            await self._announce_child(child, tool)
        if child.finished or not self.client_supports_subagents:
            return
        child.run_id = event.run_id
        if event.payload_omitted or (
            event.event_type == "CUSTOM" and (event.payload or {}).get("name") == "a13n.display.reset"
        ):
            await self._finish_child(turn, child, "observation_lost")
            return
        if event.event_type in {"RUN_FINISHED", "RUN_ERROR"}:
            page = await _finish_read_on_cancel(
                self.app.query_child_executions(
                    parent_thread_id=event.parent_thread_id or session_id,
                    execution_id=execution_id,
                )
            )
            status = page.executions[0].persisted_status if page.executions else "lost"
            if status != "running":
                await self._publish_child_tool_targets(event.parent_thread_id or session_id, execution_id, turn, child)
                await self._finish_child(turn, child, status)
            return
        await self._scoped_update(child.session_id, turn, event, event.payload or {})

    async def _publish_child_tool_targets(
        self, parent_thread_id: str, execution_id: str, turn: _Turn, child: _AcpChild
    ) -> None:
        tools = {
            call_id: tool
            for (owner, call_id), tool in turn.tools.items()
            if owner == child.session_id and tool.output_truncated
        }
        if not tools:
            return
        try:
            targets = await _finish_read_on_cancel(
                self.app.saved_child_tool_output_targets(parent_thread_id, execution_id, tuple(tools))
            )
        except StoreConflictError:
            return  # The selected child detail is no longer retained.
        for target in targets:
            if not isinstance(target.location, ChildToolOutputLocation):
                continue
            tool = tools[target.location.tool_call_id]
            tool.saved_output_target = target.model_dump(mode="json")
            await self.client.session_update(child.session_id, ToolCallProgress(**tool.fields(only_status=True)))

    @staticmethod
    def _has_live_children(turn: _Turn) -> bool:
        return any(child.execution_id is not None and not child.finished for child in turn.children.values())

    async def _watch_children(self, session_id: str, turn: _Turn, after: LiveCursor) -> None:
        try:
            async with self.app.live_events(root_thread_id=session_id, after=after) as events:
                async for event in events:
                    if event.run_kind == "child":
                        await self._async_child_update(session_id, turn, event)
                    if not self._has_live_children(turn):
                        return
        except LivePresentationError:
            # A child is an independent operation. Surface the loss without
            # reporting successful completion or cancelling the child's Run.
            for child in turn.children.values():
                if child.execution_id is not None and not child.finished:
                    await self._finish_child(turn, child, "observation_lost")
        except (ConnectionError, HarnessUiError, RequestError):
            return

    async def _project_update(self, session_id: str, turn: _Turn, event: LiveEvent, payload: dict[str, Any]) -> None:
        for change in event.item.changes if event.item is not None else ():
            if isinstance(change, ItemCreation):
                item = change.item
                if item.kind != "tool_call":
                    continue
                call_id, name = item.content.get("toolCallId"), item.content.get("toolCallName")
                if not isinstance(call_id, str) or not isinstance(name, str):
                    continue
                tool = await self._tool(session_id, turn, call_id, name)
                tool.display_id = item.id
                tool.started_at = item.started_at
                turn.tool_items[item.id] = tool
                await self._apply_tool_patch(session_id, tool, item.content, item.state, item.ended_at)
            elif (tool := turn.tool_items.get(change.id)) is not None:
                await self._apply_tool_patch(
                    session_id,
                    tool,
                    change.set,
                    change.fields.get("state"),
                    change.fields.get("ended_at"),
                )
        # Detached child publications carry raw observations without ItemPatch.
        if event.item is None and isinstance(call_id := payload.get("toolCallId"), str):
            if (tool := turn.tools.get((session_id, call_id))) is not None and tool.status in {
                "pending",
                "in_progress",
            }:
                if event.event_type == "TOOL_CALL_ARGS" and isinstance(delta := payload.get("delta"), str):
                    tool.append_argument(delta)
                elif event.event_type == "TOOL_CALL_END":
                    tool.complete_arguments()
                    await self._send_tool(session_id, tool)
                elif event.event_type == "TOOL_CALL_RESULT":
                    meta = payload.get("metadata")
                    failed = isinstance(meta, dict) and meta.get(SYSTEM_FAILURE_METADATA_KEY) is True
                    tool.finish(payload.get("content"), outcome="failed" if failed else "success")
                    await self._send_tool(session_id, tool)
        if event.event_type == "CUSTOM":
            if self.profile_events and event.app_card is not None:
                card, _ = json_preview(event.app_card.model_dump(mode="json"), limit=16 * 1024)
                if isinstance(card, dict):
                    await self._event(session_id, turn, "app_card", card)
            await self._custom_update(session_id, turn, payload)
        elif event.event_type == "TOOL_CALL_START" and isinstance(call_id := payload.get("toolCallId"), str):
            name = payload.get("toolCallName")
            if isinstance(name, str) and (session_id, call_id) not in turn.tools:
                await self._send_tool(session_id, await self._tool(session_id, turn, call_id, name))
        elif (
            event.event_type == "TEXT_MESSAGE_CONTENT"
            or (event.event_type == "REASONING_MESSAGE_CONTENT" and payload.get("acpReasoningSummary") is True)
        ) and isinstance(delta := payload.get("delta"), str):
            message_id = payload.get("messageId")
            chunk = AgentMessageChunk if event.event_type == "TEXT_MESSAGE_CONTENT" else AgentThoughtChunk
            await self.client.session_update(
                session_id,
                chunk(
                    content=TextContentBlock(type="text", text=delta),
                    message_id=message_id if isinstance(message_id, str) else None,
                ),
            )

    async def _apply_tool_patch(
        self,
        session_id: str,
        tool: AcpTool,
        content: dict[str, Any],
        state: str | None,
        ended_at: datetime | None,
    ) -> None:
        if "arguments" in content and content.get("arguments_complete") is True:
            tool.argument(content["arguments"])
        if isinstance(edit := content.get("applied_edit"), dict):
            tool.applied_edit(edit)
        tool.truncated |= content.get("truncated") is True
        if state in {"completed", "failed", "interrupted"}:
            outcome = content.get("outcome")
            if outcome not in {"success", "failed", "denied", "interrupted", "retried"}:
                outcome = "success" if state == "completed" else state
            tool.finish(
                content.get("value", content.get("result_parts", content.get("result"))),
                outcome=outcome,
                ended_at=ended_at,
            )
        elif tool.sent and not ("applied_edit" in content or content.get("arguments_complete") is True):
            return
        await self._send_tool(session_id, tool)

    async def _peer_child(self, session_id: str, turn: _Turn, peer_id: str) -> _AcpChild | None:
        key = session_id, peer_id
        child = turn.peer_children.get(key)
        if child is None and len(turn.peer_children) < 128:
            child = turn.peer_children[key] = _AcpChild(f"peer-{uuid4().hex}", session_id, None, peer_id)
            await self.client.session_update(
                session_id, SessionUpdateSubagentUpdate(session_id=child.session_id, state=StateUpdate1())
            )
        return child

    async def _peer_tool(self, session_id: str, tool: AcpTool, value: dict[str, Any], *, announce: bool = True) -> None:
        try:
            update = ToolCallProgress.model_validate(value)
        except ValidationError:
            return
        if update.title:
            tool.title = update.title[:256]
        if update.kind:
            tool.kind = update.kind
        if update.raw_input is not None:
            tool.argument(update.raw_input)
        if update.raw_output is not None or update.status in {"completed", "failed"}:
            tool.finish(
                update.raw_output if update.raw_output is not None else tool.output,
                outcome=tool.outcome or ("failed" if update.status == "failed" else "success"),
            )
        elif update.status == "in_progress" and tool.status == "pending":
            tool.status = "in_progress"
        for location in update.locations or []:
            for alias in tool.roots:
                tool.add_location(alias, location.path, line=location.line)
        for content in update.content or []:
            if isinstance(content, schema.FileEditToolCallContent):
                for alias in tool.roots:
                    tool.applied_edit(
                        {
                            "alias": alias,
                            "file_path": content.path,
                            "before": content.old_text,
                            "after": content.new_text,
                        }
                    )
            elif isinstance(content, schema.ContentToolCallContent):
                block = content.content
                if isinstance(block, schema.TextContentBlock):
                    text, _ = json_preview(block.text, limit=8192)
                    if isinstance(text, str) and text and not tool.output:
                        tool.output = text
                elif isinstance(block, schema.ImageContentBlock | schema.AudioContentBlock):
                    if len(tool.media) >= 4 or len(block.data) > 32 * 1024:
                        tool.truncated = True
                        continue
                    kind = "image/" if isinstance(block, schema.ImageContentBlock) else "audio/"
                    if block.mime_type.startswith(kind):
                        with suppress(ValueError):
                            base64.b64decode(block.data, validate=True)
                            if isinstance(block, schema.ImageContentBlock):
                                block = block.model_copy(update={"uri": None})
                            public = schema.ContentToolCallContent(content=block)
                            if public not in tool.media:
                                tool.media.append(public)
        terminal, _ = json_preview(value.get("terminalPreview"), limit=12 * 1024)
        if isinstance(terminal, dict):
            tool.terminal_preview = terminal
        if announce:
            await self._send_tool(session_id, tool)

    async def _peer_update(self, session_id: str, turn: _Turn, name: str, value: dict[str, Any]) -> None:
        if name == "usage" and session_id in self.sessions:
            if value.get("cleared") is True:
                turn.peer_context = None
                turn.reported_usage = None
                if self.profile_events:
                    await self._event(session_id, turn, "context_invalidated", {"reason": "peer"})
            if (cost := value.get("cost")) is not None:
                turn.peer_cost = PeerSessionCost.model_validate(cost)
            used, size = value.get("used"), value.get("size")
            if type(used) is int and type(size) is int and used >= 0 and size > 0:
                turn.peer_context = ContextUsageView(
                    thread_id=session_id, latest_request_tokens=used, context_window=size
                )
                await self._publish_usage(
                    session_id,
                    turn,
                    turn.peer_context,
                    usage_data(await self.app.thread_usage(thread_id=session_id)),
                    None,
                )
        elif name == "usage_report" and session_id in self.sessions:
            coverage = usage_coverage(value, None)
            if coverage is not None and coverage.context_breakdown is not None and turn.peer_context is not None:
                turn.peer_context = turn.peer_context.model_copy(
                    update={"context_breakdown": coverage.context_breakdown}
                )
        elif name == "notice" and self.client_supports_notices:
            await self.client.session_update(session_id, schema.SessionUpdateNotice.model_validate(value))
        elif name == "plan":
            if value.get("type") == "removed":
                update = schema.AgentPlanRemovedUpdate.model_validate(value)
            elif value.get("type") == "items" and not value.get("planId"):
                update = _bounded_peer_plan(value)
            else:
                update = schema.AgentPlanContentUpdate.model_validate({"plan": value})
            await self.client.session_update(session_id, update)
        elif (
            name == "subagent" and self.client_supports_subagents and isinstance(peer_id := value.get("sessionId"), str)
        ):
            child = await self._peer_child(session_id, turn, peer_id)
            if child is not None:
                update = SessionUpdateSubagentUpdate.model_validate(
                    {
                        **value,
                        "sessionId": child.session_id,
                        "state": value.get("state") or {"status": "running"},
                    }
                )
                await self.client.session_update(session_id, update)
                if isinstance(state := value.get("state"), dict) and state.get("status") == "stopped":
                    child.finished = True
        elif name == "tool" and isinstance(call_id := value.get("toolCallId"), str):
            tool = turn.tools.get((session_id, call_id))
            if tool is not None:
                await self._peer_tool(session_id, tool, value)
        elif name == "compaction":
            if session_id in self.sessions and value.get("status") in {"in_progress", "completed"}:
                turn.peer_context = None
                turn.reported_usage = None
            if self.client_supports_compaction:
                payload = dict(value)
                if isinstance(summary := payload.get("summary"), str):
                    payload["summary"] = [{"type": "text", "text": summary}]
                await self.client.session_update(session_id, SessionUpdateCompactionUpdate.model_validate(payload))

    async def _custom_update(self, session_id: str, turn: _Turn, payload: dict[str, Any]) -> None:
        assembled = turn.custom_events.accept(payload)
        if assembled is None:
            return
        name = assembled.get("name")
        value = assembled.get("value")
        if isinstance(name, str) and name.startswith("a13n.acp.") and isinstance(value, dict):
            with suppress(ValidationError):
                await self._peer_update(session_id, turn, name.removeprefix("a13n.acp."), value)
            return
        event = value.get("event") if isinstance(value, dict) else None
        if name == "a13n.harness-ui.tool_images" and isinstance(event, dict) and session_id in self.sessions:
            call_id, images = event.get("tool_call_id"), event.get("images")
            if (
                isinstance(call_id, str)
                and isinstance(images, list)
                and (tool := turn.tools.get((session_id, call_id))) is not None
            ):
                for image in images[:4]:
                    if (
                        isinstance(image, dict)
                        and image.get("thread_id") == session_id
                        and isinstance(attachment := image.get("attachment"), dict)
                    ):
                        if isinstance(attachment_id := attachment.get("attachment_id"), str):
                            block = await self._attachment_block(session_id, attachment_id)
                            if isinstance(block, schema.ImageContentBlock | schema.AudioContentBlock):
                                tool.media.append(schema.ContentToolCallContent(content=block))
                await self._send_tool(session_id, tool)
            return
        if name == "a13n.text_citations":
            # A citation patch can follow the last text delta. Use the same
            # native message identity without repeating text already sent.
            if self.profile_events and (citations := citation_data(event)) is not None:
                await self.client.session_update(
                    session_id,
                    AgentMessageChunk(
                        content=TextContentBlock(type="text", text=""),
                        message_id=citations["messageId"],
                        field_meta={PROFILE: citations},
                    ),
                )
            return
        if name in {"a13n.pydantic_ai.function_tool_result", "a13n.pydantic_ai.output_tool_result"} and isinstance(
            event, dict
        ):
            part = event.get("part")
            if isinstance(part, dict) and isinstance(call_id := part.get("tool_call_id"), str):
                tool = turn.tools.get((session_id, call_id))
                if tool is not None and tool.status in {"pending", "in_progress"}:
                    outcome = part.get("outcome")
                    if part.get("part_kind") == "retry-prompt":
                        outcome = "retried"
                    if outcome in {"failed", "denied", "interrupted", "retried"}:
                        tool.finish(part.get("content"), outcome=outcome)
                        await self._send_tool(session_id, tool)
            return
        if name == "a13n.context.compaction_summary" and isinstance(event, dict):
            if not self.client_supports_compaction:
                return
            operation_id = event.get("operation_id")
            summary = event.get("summary")
            if isinstance(operation_id, str) and operation_id and isinstance(summary, str):
                previous = turn.compactions.get(operation_id)
                update = (
                    previous or SessionUpdateCompactionUpdate(compaction_id=operation_id, status="in_progress")
                ).model_copy(update={"summary": [TextContentBlock(text=summary)]})
                turn.compactions[operation_id] = update
                await self.client.session_update(session_id, update)
            return
        native = event.get("payload") if isinstance(event, dict) else None
        if not isinstance(native, dict):
            return
        if (record := diagnostic(name, native)) is not None:
            kind, data = record
            if self.client_supports_notices and (update := notice(kind, data)) is not None:
                await self.client.session_update(session_id, update)
            if self.profile_events:
                await self._event(session_id, turn, kind, data)
        if name in {"a13n.harness.context", "a13n.harness.state"} and any(
            child.session_id == session_id for child in turn.children.values()
        ):
            return
        if name == "a13n.harness.tool_progress":
            with suppress(ValidationError):
                progress = ToolProgressPayload.model_validate(native)
                if (tool := turn.tools.get((session_id, progress.tool_call_id))) is not None and tool.status in {
                    "pending",
                    "in_progress",
                }:
                    tool.status = "in_progress"
                    public, _ = json_preview(progress.model_dump(mode="json", exclude_none=True), limit=4096)
                    await self._send_tool(
                        session_id, tool, metadata={"progress": public} if public is not None else None
                    )
            return
        if name == "a13n.harness.tool.filesystem.changed":
            call_id = native.get("tool_call_id")
            if isinstance(call_id, str) and (tool := turn.tools.get((session_id, call_id))) is not None:
                with suppress(ValidationError):
                    changes = FilesystemChangedValue.model_validate(native.get("value"))
                    for change in changes.changes:
                        tool.add_location(change.alias, change.path)
                        tool.add_location(change.destination_alias or change.alias, change.destination)
                    await self._send_tool(session_id, tool)
            return
        if name == "a13n.harness.context":
            event_type = native.get("type")
            operation_id = native.get("operation_id")
            previous = turn.compactions.get(operation_id) if isinstance(operation_id, str) else None
            if previous is not None and previous.status in {"completed", "failed"}:
                return
            if event_type in {"compaction_started", "compaction_completed"}:
                turn.usage.invalidate_context()
                turn.reported_usage = None
                if self.profile_events:
                    await self._event(session_id, turn, "context_invalidated", {"reason": "compaction"})
            if event_type == "environment_changed" and native.get("kind") != "refreshed":
                turn.path_root_checked = True
                turn.path_roots.clear()
                for tool in turn.tools.values():
                    tool.locations.clear()
                    tool.diff = None
            if not self.client_supports_compaction:
                return
            if isinstance(operation_id, str) and operation_id:
                if event_type == "compaction_started" and previous is None:
                    update = SessionUpdateCompactionUpdate(compaction_id=operation_id, status="in_progress")
                elif event_type == "compaction_completed":
                    update = SessionUpdateCompactionUpdate(
                        compaction_id=operation_id, status="completed", summary=previous.summary if previous else None
                    )
                elif event_type == "compaction_failed":
                    parts = [
                        part
                        for part in (native.get("error_code"), native.get("reason"))
                        if isinstance(part, str) and part
                    ]
                    update = SessionUpdateCompactionUpdate(
                        compaction_id=operation_id,
                        status="failed",
                        summary=previous.summary if previous else None,
                        error=": ".join(parts) if parts else None,
                    )
                else:
                    return
                turn.compactions[operation_id] = update
                await self.client.session_update(session_id, update)
            return
        if native.get("type") == "task_changed" and name == "a13n.harness.state":
            task = TaskChangedPayload.model_validate(native).task
            plan = (
                self.sessions[session_id].plan
                if session_id in self.sessions
                else turn.child_plans.setdefault(session_id, {})
            )
            if task.id not in plan and len(plan) >= 256:
                del plan[next(iter(plan))]
            plan[task.id] = _plan_entry(task.id, task.subject, task.status)
            await self.client.session_update(session_id, AgentPlanUpdate(entries=list(plan.values())))
        elif native.get("type") == "usage_report" and name == "a13n.harness.usage":
            if session_id in self.sessions:
                await self._usage_report(session_id, turn, UsageReportPayload.model_validate(native))

    async def _event(self, session_id: str, turn: _Turn, kind: str, data: dict[str, Any]) -> None:
        await self.client.ext_notification(
            "a13n/event",
            {
                "version": PROFILE_VERSION,
                "sessionId": session_id,
                "runId": turn.run_id,
                "event": kind,
                "data": data,
            },
        )

    async def _turn_context(self, session_id: str, turn: _Turn) -> ContextUsageView:
        if turn.peer_context is not None:
            return turn.peer_context
        context = await self.app.context_usage(session_id)
        if not turn.usage.accepts_context(context):
            return ContextUsageView(
                thread_id=session_id, model_id=context.model_id, thinking_summary=context.thinking_summary
            )
        return context

    async def _usage_report(self, session_id: str, turn: _Turn, report: UsageReportPayload) -> None:
        turn.usage.observe(report, turn.run_id)
        context = await self._turn_context(session_id, turn)
        rich = self.profile_events or self.profile_breakdown
        report_view = report_data(report, breakdown=self.profile_breakdown) if rich else None
        # Changes are persisted before their report. Read cumulative totals once
        # per report, at the final chunk, without summing overlapping chunks.
        usage = None
        if report.chunk_index + 1 == report.chunk_count:
            usage = usage_data(await self.app.thread_usage(thread_id=session_id))
        await self._publish_usage(session_id, turn, context, usage, report_view)

    async def _publish_usage(
        self,
        session_id: str,
        turn: _Turn,
        context: ContextUsageView,
        usage: dict[str, Any] | None,
        report_view: dict[str, Any] | None,
    ) -> None:
        combined = usage["combined"] if usage is not None else None
        amount = combined["modelCostUsd"] if combined is not None and not combined["costPartial"] else None
        meta = {"context": context_data(context, breakdown=self.profile_breakdown)}
        if turn.peer_cost is not None:
            meta["peerReportedSessionCost"] = turn.peer_cost.model_dump(mode="json")
        if usage is not None:
            meta["usage"] = usage
        if report_view is not None:
            meta["usageReport"] = report_view
        used, size = context.latest_request_tokens, context.context_window
        if (
            used is not None
            and size is not None
            and usage is not None
            and (report_view is not None or turn.reported_usage != (used, size, amount, turn.peer_cost))
        ):
            number = float(amount) if amount is not None else None
            cost = (
                Cost(amount=turn.peer_cost.amount, currency=turn.peer_cost.currency)
                if turn.peer_cost is not None
                else (Cost(amount=number, currency="USD") if number is not None and isfinite(number) else None)
            )
            await self.client.session_update(
                session_id, UsageUpdate(used=used, size=size, cost=cost, field_meta={PROFILE: meta})
            )
            turn.usage.reported_context = context.record_id
            turn.reported_usage = used, size, amount, turn.peer_cost
        elif report_view is not None:
            await self.client.ext_notification(
                "a13n/usage_report", {"sessionId": session_id, "version": PROFILE_VERSION, **meta}
            )


class _TurnCapability(AbstractCapability[AgentContext]):
    """Expose summary text from the audited Responses and Google adapters.

    The pinned Responses parser keeps raw `reasoning_text` in
    `provider_details["raw_content"]`, and ciphertext in `signature`. Both
    fields are intentionally ignored, including on parts carrying a summary.
    """

    def __init__(
        self,
        notifications: asyncio.Queue[_TurnNotice],
        *,
        snapshot: Callable[[dict[str, str]], None],
        system: str | None = None,
    ) -> None:
        self.notifications = notifications
        self.snapshot = snapshot
        self.system = system
        self._thoughts: dict[tuple[object, int], tuple[str, int]] = {}

    async def prepare_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        # Per-attempt parameters stay out of the saved conversation and its forks.
        if self.system is None:
            return request_context
        params = request_context.model_request_parameters
        instructions = [*(params.instruction_parts or ()), InstructionPart(self.system, dynamic=True)]
        return replace(request_context, model_request_parameters=replace(params, instruction_parts=instructions))

    async def before_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        self._thoughts.clear()
        self.snapshot(dict(ctx.deps.unattended_tool_exclusions))
        return request_context

    async def before_tool_execute(
        self,
        ctx: RunContext[AgentContext],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: ValidatedToolArgs,
    ) -> ValidatedToolArgs:
        raw = (tool_def.metadata or {}).get(HARNESS_TOOL_METADATA_KEY)
        tool_id = (
            raw.tool_id
            if isinstance(raw, HarnessToolMetadata)
            else raw.get("tool_id")
            if isinstance(raw, dict)
            else None
        )
        self.notifications.put_nowait(_ToolRunning(call, tool_id if isinstance(tool_id, str) else None))
        return args

    async def on_event(self, ctx: RunContext[AgentContext], *, event: AgentStreamEvent) -> None:
        model = ctx.model
        while isinstance(model, WrapperModel) and not isinstance(model, CodexRequestModel):
            model = model.wrapped
        if not isinstance(model, (CodexRequestModel, OpenAIResponsesModel, GoogleAIPlanModel, GoogleModel)):
            return
        if not isinstance(event, PartStartEvent | PartDeltaEvent | PartEndEvent):
            return
        key = (event.origin, event.index)
        if isinstance(event, PartDeltaEvent):
            if not isinstance(event.delta, ThinkingPartDelta) or (state := self._thoughts.get(key)) is None:
                return
            message_id, length = state
            text = event.delta.content_delta or ""
        elif isinstance(event.part, ThinkingPart):
            origin = event.origin
            native_run = origin.run_id if origin is not None else ctx.run_id
            step = origin.run_step if origin is not None else ctx.run_step
            attempt = f"{origin.attempt}-{origin.execution_attempt}" if origin is not None else "1-1"
            message_id, length = self._thoughts.get(
                key,
                (
                    f"thought-{native_run}-{step}-{attempt}-{event.index}-{event.part.id or 'summary'}",
                    0,
                ),
            )
            text = event.part.content[length:]
        else:
            return
        if isinstance(event, PartEndEvent):
            self._thoughts.pop(key, None)
            assert isinstance(event.part, ThinkingPart)
            if event.part.content:
                await ctx.deps.events.emit(AcpThoughtSummary(message_id=message_id, text=event.part.content[:8192]))
        else:
            self._thoughts[key] = (message_id, length + len(text))
        if text:
            self.notifications.put_nowait(AgentThoughtChunk(content=TextContentBlock(text=text), message_id=message_id))


def _bounded_peer_plan(value: dict[str, Any]) -> AgentPlanUpdate:
    plan = AgentPlanUpdate.model_validate(value)
    return plan.model_copy(update={"entries": plan.entries[:256]})


def _steering_input(value: object) -> ComposerInput:
    try:
        prompt = TypeAdapter(list[PromptBlock]).validate_python(value)
    except ValidationError as exc:
        raise RequestError.invalid_params({"message": "Supply valid ACP steering prompt blocks."}) from exc
    return ComposerInput(parts=composer_parts(prompt))


def _call_args(call: ToolCallPart) -> Any:
    with suppress(ValueError, TypeError, AssertionError):
        return call.args_as_dict()
    return call.args


def _plan_entry(task_id: str, subject: str, status: Literal["pending", "in_progress", "completed"]) -> PlanEntry:
    return PlanEntry(content=subject, priority="medium", status=status, field_meta={PROFILE: {"taskId": task_id}})


def _cwd(value: str) -> Path:
    directory = Path(value)
    if not directory.is_absolute() or not directory.is_dir():
        raise RequestError.invalid_params({"message": "cwd must name an existing absolute directory."})
    return directory.resolve()


def _account_usable(account: AccountProjection) -> bool:
    return account.usable or (
        account.availability == Availability.AVAILABLE and account.required_action == RequiredAction.REFRESH
    )


def _check_agent_environment(agent_id: str, profile_id: str) -> None:
    if agent_id.startswith("acp-") and profile_id != FULL_CONTROL_PROFILE_ID:
        raise RequestError.invalid_params({"message": "An external ACP Agent requires Full Control."})


def _app_error(error: HarnessUiError) -> RequestError:
    data = {"code": error.code, "message": str(error)}
    if error.code == "acp_auth_required":
        return RequestError.auth_required(data)
    if error.code in {
        "thread_agent_missing",
        "thread_agent_invalid",
        "thread_environment_missing",
        "acp_requires_native_environment",
        "project_ambiguous",
    }:
        return RequestError.invalid_params(data)
    return RequestError.invalid_request(data)


def _cursor_id(key: str) -> str:
    return f"cursor-{sha256(key.encode()).hexdigest()}"


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or not value.strip():
        raise RequestError.invalid_params({"message": "Invalid session, turn or input ID."})
    return value
