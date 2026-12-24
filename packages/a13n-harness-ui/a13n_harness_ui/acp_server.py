"""Agent Client Protocol v1 adapter over the Harness UI App."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Coroutine, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from importlib.metadata import version
from math import isfinite
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from a13n_harness.context import AgentContext
from a13n_harness.events import FilesystemChangedValue, TaskChangedPayload, ToolProgressPayload, UsageReportPayload
from a13n_harness.models.codex import CodexRequestModel
from a13n_harness.tools.approval import APPROVAL_PRESENTATION_KEY, ApprovalPresentation
from a13n_harness.tools.diagnostics import SYSTEM_FAILURE_METADATA_KEY
from a13n_harness.tools.metadata import HARNESS_TOOL_METADATA_KEY, HarnessToolMetadata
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
    SessionConfigOptionSelect,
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
    ToolCallStart,
    UnarchiveSessionResponse,
    UsageUpdate,
    UserMessageChunk,
)
from pydantic import TypeAdapter, ValidationError
from pydantic_ai import DeferredToolRequests, DeferredToolResults, RunContext, ToolFailed
from pydantic_ai.capabilities import AbstractCapability, HandleDeferredToolCalls, ValidatedToolArgs
from pydantic_ai.messages import AgentStreamEvent, InstructionPart, PartEndEvent, ThinkingPart, ToolCallPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.tools import ToolApproved, ToolDefinition, ToolDenied

from a13n_harness_ui.acp_events import citation_data, diagnostic, notice
from a13n_harness_ui.acp_inspect import AcpInspection, available_commands, context_data, slash_command, usage_data
from a13n_harness_ui.acp_options import InitialOptions, ModelOptions, validate_initial
from a13n_harness_ui.acp_prompt import composer_parts
from a13n_harness_ui.acp_tools import AcpTool, json_preview
from a13n_harness_ui.acp_usage import AcpTurnUsage, report_data
from a13n_harness_ui.app import HarnessUiApp
from a13n_harness_ui.configuration.models import (
    CodexSubscriptionAuthentication,
    GrokSubscriptionAuthentication,
    PluginSubscriptionAuthentication,
)
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch, LocalRoots
from a13n_harness_ui.errors import HarnessUiError, LivePresentationError
from a13n_harness_ui.live import LiveCursor, LiveEvent, LiveSubscription
from a13n_harness_ui.model_accounts.models import AccountStoreError, Availability
from a13n_harness_ui.root_inputs import StrictRootInputs
from a13n_harness_ui.session_mcp import PROFILE, PROFILE_VERSION, SessionMcpServer, select_session_mcp
from a13n_harness_ui.surfaces import (
    ContextUsageView,
    RootActivityState,
    RootOperationStatus,
    RootOperationView,
    RootRunReceipt,
    RunModelOverrides,
    ThreadDetail,
    ThreadMetadataMutation,
    ThreadMetadataPatch,
    ThreadSummary,
    TranscriptEntry,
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
    reported_usage: tuple[int, int, str | None] | None = None
    peer_context: ContextUsageView | None = None
    compactions: dict[str, str] = field(default_factory=dict)
    custom_events: CustomEventAssembler = field(default_factory=CustomEventAssembler)
    run_id: str | None = None
    tools: dict[tuple[str, str], AcpTool] = field(default_factory=dict)
    tool_items: dict[str, AcpTool] = field(default_factory=dict)
    children: dict[str, _AcpChild] = field(default_factory=dict)
    cursor: LiveCursor | None = None
    path_roots: dict[str, Path] = field(default_factory=dict)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    path_root_checked: bool = False
    approvals: set[asyncio.Future[ToolApproved | ToolDenied]] = field(default_factory=set)

    def cancel(self) -> None:
        self.cancel_requested = True
        for answer in self.approvals:
            if not answer.done():
                answer.set_result(ToolDenied())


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
        and thread.configuration.agent_source.kind == "agent"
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
    override: RunModelOverrides = field(default_factory=RunModelOverrides)
    options: list[SessionConfigOptionSelect] = field(default_factory=list)
    setup: SessionInfoUpdate | None = None
    dirty: bool = False
    title: str | None = None
    plan: dict[str, PlanEntry] = field(default_factory=dict)
    exclusions: dict[str, str] | None = None
    observers: set[asyncio.Task[None]] = field(default_factory=set)

    @property
    def environment(self) -> EnvironmentSelectionPatch:
        return EnvironmentSelectionPatch(local_roots=self.roots, default_environment="workspace")


class AcpAgent:
    def __init__(self, app: HarnessUiApp, *, unattended: bool = False) -> None:
        self.app = app
        self.unattended = unattended
        self.client: Client
        self.initialized = False
        self.client_supports_compaction = False
        self.client_supports_notices = False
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
        profile = _profile(capabilities.field_meta or {}) or {}
        self.initialized = True
        self.client_supports_compaction = session is not None and session.compaction is not None
        self.client_supports_notices = session is not None and session.notices is not None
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
                PROFILE: {"version": PROFILE_VERSION, "unattended": self.unattended, "features": list(_FEATURES)}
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
        if source is None or not (agent_id := source.document.defaults.agent):
            return AuthStatusResponse(state="unauthenticated")
        if (agent := source.agents.get(agent_id)) is None:
            return AuthStatusResponse(state="unknown")
        if not agent.model or not (model := source.models.get(agent.model)):
            return AuthStatusResponse(state="unauthenticated")
        auth = model.authentication
        try:
            if auth.kind == "api_key":
                usable = (
                    bool(os.environ.get(auth.env, "").strip())
                    if auth.env
                    else any(key.credential_ref == auth.credential_ref for key in await self.app.list_api_keys())
                )
            else:
                if (
                    isinstance(
                        auth,
                        CodexSubscriptionAuthentication
                        | GrokSubscriptionAuthentication
                        | PluginSubscriptionAuthentication,
                    )
                    and auth.group
                ):
                    return AuthStatusResponse(state="unknown")
                provider = (
                    auth.provider if auth.kind == "plugin_subscription" else auth.kind.removesuffix("_subscription")
                )
                account = await self.app.inspect_model_account(provider)
                if account.availability in (Availability.UNSUPPORTED, Availability.INCOMPATIBLE):
                    return AuthStatusResponse(state="unknown")
                usable = account.usable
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
                {"message": "Select a visible independent native-Agent Thread with a local root."}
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
        return _Session(roots, servers, meta, system), initial

    async def _open(
        self, session: _Session, initial: InitialOptions, thread: ThreadSummary, *, replay: ThreadDetail | None = None
    ) -> None:
        session_id = thread.thread_id
        selection = await self._model_options(session_id)
        session.override = selection.initial(initial)
        session.options = selection.render(session.override)
        session.setup = SessionInfoUpdate(title=thread.title, updated_at=thread.updated_at.isoformat())
        if replay is not None:
            await self._replay_history(session_id, replay.continuation_id)
        await self._detach(session_id)
        self.sessions[session_id] = session

    async def new_session(
        self, cwd: str, mcp_servers: Sequence[object] | None = None, **kwargs: Any
    ) -> NewSessionResponse:
        session, initial = self._candidate(cwd, mcp_servers, kwargs)
        directory = Path(session.roots[0])
        try:
            if self.terminal_auth_advertised and not await self.app.cwd_session_model_configured(directory):
                await self.app.reload_configuration()
                if not await self.app.cwd_session_model_configured(directory):
                    raise RequestError.auth_required({"message": "Run a13n-harness-ui acp --setup to connect a model."})
            project_id = await self.app.ensure_cwd_project(directory)
            thread = await self.app.create_thread(
                defaults=RootThreadDefaults(
                    project_id=project_id,
                    native_agent_only=True,
                    local_roots=session.roots,
                    default_environment="workspace",
                )
            )
            await self._open(session, initial, thread)
        except HarnessUiError as exc:
            raise _app_error(exc) from exc
        return NewSessionResponse(
            session_id=thread.thread_id, field_meta=session.meta, config_options=[*session.options]
        )

    async def resume_session(
        self, session_id: str, cwd: str, mcp_servers: Sequence[object] | None = None, **kwargs: Any
    ) -> ResumeSessionResponse:
        session, _ = await self._admit_existing_session(session_id, cwd, mcp_servers, kwargs)
        return ResumeSessionResponse(field_meta=session.meta, config_options=[*session.options])

    async def load_session(
        self, session_id: str, cwd: str, mcp_servers: Sequence[object] | None = None, **kwargs: Any
    ) -> LoadSessionResponse:
        session, _ = await self._admit_existing_session(session_id, cwd, mcp_servers, kwargs, replay=True)
        return LoadSessionResponse(field_meta=session.meta, config_options=[*session.options])

    async def fork_session(
        self,
        session_id: str,
        cwd: str,
        cursor_id: str | None = None,
        mcp_servers: Sequence[object] | None = None,
        **kwargs: Any,
    ) -> ForkSessionResponse:
        if cursor_id is not None:
            raise RequestError.invalid_params({"message": "Fork only supports the latest saved history."})
        session, target = await self._admit_existing_session(session_id, cwd, mcp_servers, kwargs, fork=True)
        return ForkSessionResponse(session_id=target, field_meta=session.meta, config_options=[*session.options])

    async def _admit_existing_session(
        self,
        session_id: str,
        cwd: str,
        mcp_servers: Sequence[object] | None,
        metadata: dict[str, Any],
        *,
        replay: bool = False,
        fork: bool = False,
    ) -> tuple[_Session, str]:
        session, initial = self._candidate(cwd, mcp_servers, metadata)
        with self._claim(session_id):
            detail = await self._saved(session_id)
            thread = detail.thread
            _match_cwd(thread, session.roots[0])
            if thread.archived:
                raise RequestError.invalid_params({"message": "Unarchive the Thread before reopening."})
            if await self.app.active_root_operation(session_id) is not None or detail.deferred_requests:
                raise RequestError.invalid_request(
                    {"message": "Finish active runs and resolve pending decisions before reopening."}
                )
            if fork:
                thread = await self.app.fork_thread(
                    session_id, local_roots=session.roots, default_environment="workspace"
                )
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
        calls: set[str] = set()
        for entries in reversed(pages):
            for entry in entries:
                for part in entry.parts:
                    if not part.metadata.display:
                        continue
                    update: UserMessageChunk | AgentMessageChunk | ToolCallStart | ToolCallProgress
                    if part.text and part.kind in {"user", "assistant"}:
                        chunk = UserMessageChunk if part.kind == "user" else AgentMessageChunk
                        update = chunk(
                            content=TextContentBlock(type="text", text=part.text), message_id=part.display_id
                        )
                    elif part.kind == "tool_call" and part.tool_call_id and part.tool_name:
                        calls.add(part.tool_call_id)
                        update = ToolCallStart(
                            tool_call_id=part.tool_call_id, title=part.tool_name, name=part.tool_name
                        )
                    elif (
                        part.tool_call_id
                        and part.tool_call_id in calls
                        and (part.kind == "retry" or (part.kind == "tool_result" and part.outcome is not None))
                    ):
                        update = ToolCallProgress(
                            tool_call_id=part.tool_call_id,
                            status="completed" if part.outcome == "success" else "failed",
                        )
                    else:
                        continue
                    await self.client.session_update(session_id, update)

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
                    if root is None or not root.is_dir() or detail.deferred_requests:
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
        if self.slash_commands and (command := slash_command(prompt)) is not None:
            return await self._prompt_command(session_id, *command)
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
            raise RequestError.invalid_request({"message": "The session already has an open turn or resume request."})
        turn = self.turns[session_id] = _Turn(turn_id)
        session = self.sessions[session_id]

        def check_admission() -> None:
            if turn.cancel_requested or self.disconnected:
                raise _PromptCancelled

        inputs = StrictRootInputs(turn.notifications.put_nowait) if turn_id is not None or input_ids else None
        message = ComposerInput(parts=parts, source_id=inputs.prompt(input_ids) if inputs and input_ids else None)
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
                capabilities: tuple[AbstractCapability[AgentContext], ...] = (
                    _TurnCapability(
                        turn.notifications,
                        snapshot=lambda hidden: setattr(session, "exclusions", hidden),
                        system=session.system,
                    ),
                    *(server.capability() for server in session.servers),
                )
                if not self.unattended:
                    capabilities += (HandleDeferredToolCalls(self._permission_handler(turn)),)
                await self.app._submit_thread(
                    thread_id=session_id,
                    prompt=message,
                    ingress="acp_client",
                    strict_inputs=inputs,
                    run_capabilities=capabilities,
                    model_overrides=session.override,
                    environment=session.environment,
                    on_admitted=lambda receipt: setattr(turn, "receipt", receipt),
                    before_admit=check_admission,
                )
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
            if truncated_tools:
                targets = await self.app.saved_tool_output_targets(
                    session_id,
                    continuation.continuation_id,
                    tuple(truncated_tools)[:32],
                )
                for target in targets:
                    tool = truncated_tools[target.location.display_id]
                    tool.saved_output_target = target.model_dump(mode="json")
                    await self.client.session_update(session_id, ToolCallProgress(**tool.fields(only_status=True)))
            page = await self.app.get_thread_transcript(
                thread_id=session_id, expected_continuation_id=continuation.continuation_id, limit=1
            )
            if page.turns and page.entries and page.turns[-1].final_position == page.entries[-1].position:
                final["finalMessage"] = {
                    "continuationId": continuation.continuation_id,
                    "position": page.entries[-1].position,
                }
            native_usage, turn_data = turn.usage.aggregate()
            context = await self._turn_context(session_id, turn)
            final.update(
                turnUsage=turn_data,
                threadUsage=usage_data(await self.app.thread_usage(thread_id=session_id)),
                contextUsage=context_data(context, breakdown=self.profile_breakdown),
            )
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
                del self.turns[session_id]
                turn.done.set()

    async def _prompt_command(self, session_id: str, name: str, args: list[str]) -> PromptResponse:
        if session_id in self.turns or session_id in self.changing:
            raise RequestError.invalid_request({"message": "The session already has an open turn or resume request."})
        turn = self.turns[session_id] = _Turn(None)
        try:
            data, markdown = await self._inspection(session_id).command(name, args)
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
            if self.slash_commands:
                await self.client.session_update(
                    session_id, AvailableCommandsUpdate(available_commands=available_commands())
                )
            await self._publish_session_state(session_id, session)

    async def watch_session_info(self) -> None:
        while not self.disconnected:
            try:
                async with self.app.summary_events() as subscription:
                    async for event in subscription:
                        if event.kind == "thread" and event.thread_id in self.sessions:
                            await self._refresh_session(event.thread_id)
                        elif event.kind == "configuration":
                            for session_id in tuple(self.sessions):
                                await self._refresh_session(session_id)
            except LivePresentationError:
                # Summary hints can be coalesced; refresh directly after a gap.
                for session_id in tuple(self.sessions):
                    await self._refresh_session(session_id)
            else:
                break

    async def _session_snapshot(self, session_id: str):
        return (await self.app.get_thread(session_id)).thread, await self._model_options(session_id)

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
        if session.setup is not None or session.title != info.title:
            session.setup = None
            await self.client.session_update(session_id, info)
            session.title = info.title
        if selection is not None and not self.disconnected and self.sessions.get(session_id) is session:
            options = selection.render(session.override)
            if session.options != options:
                await self.client.session_update(session_id, ConfigOptionUpdate(config_options=[*options]))
                session.options = options

    def _permission_handler(self, turn: _Turn):
        async def handle(ctx: RunContext[AgentContext], requests: DeferredToolRequests) -> DeferredToolResults:
            approvals = {}
            for call in requests.approvals:
                if self.disconnected or turn.cancel_requested:
                    break
                answer: asyncio.Future[ToolApproved | ToolDenied] = asyncio.get_running_loop().create_future()
                turn.approvals.add(answer)
                turn.notifications.put_nowait(_Approval(call, answer, requests.metadata.get(call.tool_call_id, {})))
                try:
                    decision = await answer
                except asyncio.CancelledError:
                    if not turn.cancel_requested:
                        raise
                    decision = ToolDenied()
                finally:
                    turn.approvals.discard(answer)
                approvals[call.tool_call_id] = decision
            # Pydantic dispatches only after it receives the whole batch.
            if self.disconnected or turn.cancel_requested:
                approvals.update((call.tool_call_id, ToolDenied()) for call in requests.approvals)
            return DeferredToolResults(
                approvals=approvals,
                calls={
                    call.tool_call_id: ToolFailed("Client cannot answer this tool input request.")
                    for call in requests.calls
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
            response = await self.client.request_permission(
                session_id,
                tool.approval(metadata),
                [
                    PermissionOption(option_id="allow-once", name="Allow once", kind="allow_once"),
                    PermissionOption(option_id="reject-once", name="Reject once", kind="reject_once"),
                ],
            )
            outcome = response.outcome
            if not turn.cancel_requested and outcome.outcome == "selected" and outcome.option_id == "allow-once":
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
        except (ConnectionError, RequestError):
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

    async def _model_options(self, session_id: str) -> ModelOptions:
        source = await self.app.current_configuration()
        if source is None or not source.models:
            return ModelOptions(None)
        inspection = await self.app.inspect_thread_configuration(session_id)
        return ModelOptions(source, inspection.next_model_id, inspection.next_run.configuration.model_controls)

    async def session_options(
        self, cwd: str, additional_directories: list[str] | None = None, session_id: str | None = None, **kwargs: Any
    ) -> SessionOptionsResponse:
        self._require_initialized()
        roots = _roots(cwd, additional_directories)
        try:
            if session_id is not None:
                detail = await self._saved(session_id)
                _match_cwd(detail.thread, roots[0])
                options = await self._model_options(session_id)
            else:
                source = await self.app.current_configuration()
                options = ModelOptions(source, self.app.cwd_session_model(source, Path(roots[0])) if source else None)
        except HarnessUiError as exc:
            raise _app_error(exc) from exc
        return SessionOptionsResponse(config_options=[*options.render()])

    async def set_config_option(
        self, session_id: str, config_id: str, value: str, **kwargs: Any
    ) -> SetSessionConfigOptionResponse:
        self._require_session(session_id)
        with self._claim(session_id):
            session = self.sessions[session_id]
            options = await self._model_options(session_id)
            session.override = options.select(session.override, config_id, value)
            session.exclusions = None
            updated = options.render(session.override)
            if session.options != updated:
                session.options = updated
                await self.client.session_update(session_id, ConfigOptionUpdate(config_options=[*updated]))
            return SetSessionConfigOptionResponse(config_options=[*updated])

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "a13n/inspect":
            session_id = _identifier(params.get("sessionId"))
            self._require_session(session_id)
            try:
                return await self._inspection(session_id).inspect(params)
            except HarnessUiError as exc:
                raise _app_error(exc) from exc
        if method != "a13n/steer":
            raise RequestError.method_not_found(f"_{method}")
        session_id = _identifier(params.get("sessionId"))
        self._require_session(session_id)
        turn_id = _identifier(params.get("turnId"))
        input_id = _identifier(params.get("inputId"))
        message = params.get("text")
        if not isinstance(message, str) or not message.strip():
            raise RequestError.invalid_params({"message": "Steering text must not be blank."})
        turn = self.turns.get(session_id)
        if turn is None or turn.turn_id != turn_id or turn.cancel_requested or turn.receipt is None:
            return {"delivery": "not_delivered"}
        try:
            delivery = await self.app.steer_root_operation_strict(
                turn.receipt.receipt_id, input_id=input_id, message=message
            )
        except HarnessUiError:
            return {"delivery": "unknown"}
        return {"delivery": delivery}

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
            await self._ask_approval(session_id, turn, update)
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
            await self.client.ext_notification(
                "a13n/input_accepted", {"sessionId": session_id, "turnId": turn.turn_id, "inputId": update}
            )
        else:
            await self.client.session_update(session_id, update)

    async def _tool(self, session_id: str, turn: _Turn, call_id: str, name: str) -> AcpTool:
        if (tool := turn.tools.get((session_id, call_id))) is None:
            if turn.receipt is not None and session_id in self.sessions and not turn.path_root_checked:
                capture = await self.app.inspect_operation_configuration(turn.receipt.receipt_id)
                if capture is not None:
                    turn.path_root_checked = True
                    if capture.environment_adapter == "a13n.native-project-root" and not capture.environment_bindings:
                        from a13n_harness_ui.directory_aliases import local_root_aliases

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
            await self.client.session_update(session_id, tool.start())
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
                await self._finish_child(turn, child, status)
            return
        await self._scoped_update(child.session_id, turn, event, event.payload or {})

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
        elif event.event_type == "TEXT_MESSAGE_CONTENT" and isinstance(delta := payload.get("delta"), str):
            message_id = payload.get("messageId")
            await self.client.session_update(
                session_id,
                AgentMessageChunk(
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

    async def _custom_update(self, session_id: str, turn: _Turn, payload: dict[str, Any]) -> None:
        assembled = turn.custom_events.accept(payload)
        if assembled is None:
            return
        name = assembled.get("name")
        value = assembled.get("value")
        if session_id in self.sessions and isinstance(value, dict):
            if name == "a13n.acp.usage":
                used, size = value.get("used"), value.get("size")
                if type(used) is int and type(size) is int and used >= 0 and size > 0:
                    turn.peer_context = ContextUsageView(
                        thread_id=session_id, latest_request_tokens=used, context_window=size
                    )
                    usage = usage_data(await self.app.thread_usage(thread_id=session_id))
                    await self._publish_usage(session_id, turn, turn.peer_context, usage, None)
                return
            if name == "a13n.acp.compaction" and value.get("status") in {"in_progress", "completed"}:
                turn.peer_context = None
                turn.reported_usage = None
                if self.profile_events:
                    await self._event(session_id, turn, "context_invalidated", {"reason": "compaction"})
                return
        event = value.get("event") if isinstance(value, dict) else None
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
                status = turn.compactions.get(operation_id, "in_progress")
                await self.client.session_update(
                    session_id,
                    SessionUpdateCompactionUpdate(
                        compaction_id=operation_id,
                        status=status,
                        summary=[TextContentBlock(type="text", text=summary)],
                    ),
                )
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
            operation_id = native.get("operation_id")
            if isinstance(operation_id, str) and operation_id:
                if event_type == "compaction_started":
                    turn.compactions[operation_id] = "in_progress"
                    await self.client.session_update(
                        session_id,
                        SessionUpdateCompactionUpdate(compaction_id=operation_id, status="in_progress"),
                    )
                elif event_type == "compaction_completed":
                    turn.compactions[operation_id] = "completed"
                    await self.client.session_update(
                        session_id,
                        SessionUpdateCompactionUpdate(compaction_id=operation_id, status="completed"),
                    )
                elif event_type == "compaction_failed":
                    turn.compactions[operation_id] = "failed"
                    parts = [
                        part
                        for part in (native.get("error_code"), native.get("reason"))
                        if isinstance(part, str) and part
                    ]
                    await self.client.session_update(
                        session_id,
                        SessionUpdateCompactionUpdate(
                            compaction_id=operation_id,
                            status="failed",
                            error=": ".join(parts) if parts else None,
                        ),
                    )
            return
        if native.get("type") == "task_changed" and name == "a13n.harness.state":
            task = TaskChangedPayload.model_validate(native).task
            plan = (
                self.sessions[session_id].plan
                if session_id in self.sessions
                else turn.child_plans.setdefault(session_id, {})
            )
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
        if usage is not None:
            meta["usage"] = usage
        if report_view is not None:
            meta["usageReport"] = report_view
        used, size = context.latest_request_tokens, context.context_window
        if (
            used is not None
            and size is not None
            and usage is not None
            and (report_view is not None or turn.reported_usage != (used, size, amount))
        ):
            number = float(amount) if amount is not None else None
            cost = Cost(amount=number, currency="USD") if number is not None and isfinite(number) else None
            await self.client.session_update(
                session_id, UsageUpdate(used=used, size=size, cost=cost, field_meta={PROFILE: meta})
            )
            turn.usage.reported_context = context.record_id
            turn.reported_usage = used, size, amount
        elif report_view is not None:
            await self.client.ext_notification(
                "a13n/usage_report", {"sessionId": session_id, "version": PROFILE_VERSION, **meta}
            )


class _TurnCapability(AbstractCapability[AgentContext]):
    """Expose only Responses summary text from the audited adapters.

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
        # The SDK requires an async hook. This producer never awaits I/O.
        if not isinstance(event, PartEndEvent) or not isinstance(event.part, ThinkingPart) or not event.part.content:
            return
        model = ctx.model
        while isinstance(model, WrapperModel):
            model = model.wrapped
        if isinstance(model, (CodexRequestModel, OpenAIResponsesModel)):
            self.notifications.put_nowait(
                AgentThoughtChunk(
                    content=TextContentBlock(type="text", text=event.part.content),
                    message_id=f"thought-{uuid4().hex}",
                )
            )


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


def _app_error(error: HarnessUiError) -> RequestError:
    return RequestError.invalid_request({"code": error.code, "message": str(error)})


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or not value.strip():
        raise RequestError.invalid_params({"message": "Invalid session, turn or input ID."})
    return value
