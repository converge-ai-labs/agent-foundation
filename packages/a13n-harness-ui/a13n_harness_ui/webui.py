"""Same-origin HTTP delivery over one in-memory WebUI App lifetime."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hmac
import ipaddress
import json
import os
import secrets
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, aclosing, asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlsplit

import click
import uvicorn
from a13n_envd_client.eip.v1 import DirectoryListResult
from a13n_harness.providers.environment.remote_envd.pairing import (
    PAIRING_PATH,
    PairingChallenge,
    PairingRequest,
    PairingResponse,
    credential_digest,
)
from a13n_logging import get_logger
from anyio import (
    CancelScope,
    Event,
    create_task_group,
    current_time,
    fail_after,
    move_on_after,
    sleep,
    to_thread,
)
from anyio.abc import TaskStatus
from fastapi import APIRouter, Depends, FastAPI, Query, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from pydantic import Field, JsonValue, RootModel, ValidationError, model_validator
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from a13n_harness_ui import __version__, browser_macos, updater
from a13n_harness_ui.acp_auth import AcpAuthRequest, AcpAuthStatus, AcpPresetAuthRequest
from a13n_harness_ui.acp_sessions import (
    AcpCommand,
    AcpOption,
    AcpOptionChange,
    AcpOptionPreviewChange,
    AcpOptionSelection,
    AcpOptionsPreview,
    AcpPresetView,
    acp_presets,
)
from a13n_harness_ui.acp_usage import AcpAgentUsage
from a13n_harness_ui.app import AppState, AppStatus, HarnessUiApp
from a13n_harness_ui.app_plugin_web import AppAssetSessions, AppInventory, AppWebRuntime, import_map_csp
from a13n_harness_ui.bot import BotSnapshot
from a13n_harness_ui.bot_models import (
    BOT_THREAD_ID,
    BotInput,
    BotMessagesPage,
    BotNote,
    BotNotesPage,
    BotPause,
    BotSubmit,
)
from a13n_harness_ui.browser import (
    BrowserAccess,
    BrowserAccessRequest,
    BrowserCommand,
    BrowserControl,
    BrowserGeometryChange,
    BrowserGeometryRequest,
    BrowserHandbackRequest,
    BrowserRuntimeState,
    BrowserState,
)
from a13n_harness_ui.browser_setup import BrowserScan, BrowserSetup
from a13n_harness_ui.computer import ComputerStatus
from a13n_harness_ui.computer_models import ComputerModelChoice, ComputerQuickModelRequest
from a13n_harness_ui.computer_transport import computer_socket
from a13n_harness_ui.configuration import ResourceMutationRequest
from a13n_harness_ui.configuration.mcp_connection import McpConnection, McpConnectionUpdate
from a13n_harness_ui.configuration.mcp_tools import McpToolDescriptor, McpToolSelection, McpToolSettings
from a13n_harness_ui.configuration.models import BrowserConfiguration
from a13n_harness_ui.configuration.setup import SetupPreview, SetupPublication, SetupSelection
from a13n_harness_ui.configuration.views import (
    AgentToolSearchView,
    ConfigurationPublication,
    ConfigurationSourceCatalog,
    ConfigurationSourceView,
    ConfigurationValidation,
)
from a13n_harness_ui.configuration_inspection import ThreadConfigurationInspection
from a13n_harness_ui.connectors.api import register_connector_routes
from a13n_harness_ui.device_browser import (
    CDP_SUBPROTOCOL,
    CDP_TUNNEL_TOKEN_HEADER,
    DeviceBrowserPrepare,
    DeviceBrowserStatus,
    DeviceBrowserStop,
)
from a13n_harness_ui.device_transport import DeviceWebSocket
from a13n_harness_ui.devices import DeviceInfo, DeviceSummary
from a13n_harness_ui.dictation import (
    DictationChunkInput,
    DictationChunkResult,
    DictationFinalizeInput,
    DictationInput,
    DictationResult,
)
from a13n_harness_ui.display_reader import DisplayAccess, DisplayValue, DisplayWindow
from a13n_harness_ui.envd_runtime import EnvdStatus
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch
from a13n_harness_ui.environment_monitoring import MonitoringCatalog, MonitoringDetail
from a13n_harness_ui.environment_profiles import LocalProfileId
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.extensions import CatalogReference
from a13n_harness_ui.host_file_manager import FileManager, pick_directory, platform_file_manager, reveal_file
from a13n_harness_ui.host_file_transfers import (
    TRANSFER_PATH,
    FileTransferAccess,
    FileTransferRequest,
    FileTransfers,
    stream_response,
)
from a13n_harness_ui.host_files import (
    DirectoryPage,
    FileCapture,
    FileCaptureRequest,
    FileDeleteRequest,
    FileDeletion,
    FileEntry,
    FileInfo,
    FileMoveRequest,
    FileReadRequest,
    FileText,
    NativePath,
    Revision,
)
from a13n_harness_ui.host_git import (
    Comparison,
    GitCaptureRequest,
    GitDiff,
    GitDiffRequest,
    GitDiscovery,
    GitPath,
    GitStatus,
)
from a13n_harness_ui.host_terminal import TerminalCommand, TerminalCreate, TerminalFrame, TerminalView
from a13n_harness_ui.http_transport import MAX_JSON_BODY as _MAX_BODY
from a13n_harness_ui.http_transport import json_body as _body
from a13n_harness_ui.http_transport import read_json as _document
from a13n_harness_ui.inbox_models import (
    InboxItem,
    InboxItemMutation,
    InboxLocation,
    InboxMarkDoneRequest,
    InboxMarkReadRequest,
    InboxPage,
    ThreadInboxMarkReadRequest,
    ThreadInboxPost,
)
from a13n_harness_ui.interactive_transport import (
    InteractiveAuthentication,
    InteractiveOutput,
    authenticate_interactive,
    receive_text,
)
from a13n_harness_ui.latency import submit_phase, submit_timing
from a13n_harness_ui.live import LiveCursor, LiveEvent, RootStreamEvent, SummaryCursor, SummaryInvalidation
from a13n_harness_ui.mcp_apps.context import AppContext, AppContextReference, AppContextUpdate
from a13n_harness_ui.mcp_apps.messages import AppMessageReceipt, AppMessageRequest
from a13n_harness_ui.mcp_apps.models import AppPresentation, AppReference
from a13n_harness_ui.mcp_apps.operations import AppDecision, AppOperation, AppToolRequest, AppView
from a13n_harness_ui.mcp_apps.origins import origin
from a13n_harness_ui.mcp_apps.resources import AppResourceRequest
from a13n_harness_ui.mcp_apps.sandbox import serve_sandbox
from a13n_harness_ui.mcp_oauth.login import CALLBACK_PATH
from a13n_harness_ui.mcp_oauth.models import AuthorizationStatus, AuthorizationTarget, OAuthLoginStatus
from a13n_harness_ui.mcp_runtime.inputs import McpInputRequestView, McpInputResponse, McpIntegrationView
from a13n_harness_ui.model_accounts import AccountProjection, AccountStoreError
from a13n_harness_ui.model_accounts.api_keys import ApiKeyInput, ApiKeyStatus
from a13n_harness_ui.model_accounts.login import LoginCallbackInput, LoginRequest, LoginStatus
from a13n_harness_ui.model_accounts.managed import SubscriptionAccount
from a13n_harness_ui.model_accounts.models import AccountCandidate, AccountSelection
from a13n_harness_ui.model_accounts.provider_usage import CopilotUsage
from a13n_harness_ui.model_accounts.subscriptions import (
    SubscriptionAccountCreate,
    SubscriptionAccountUpdate,
    SubscriptionCatalog,
)
from a13n_harness_ui.model_accounts.usage import CodexUsage, ResetRequest, ResetResult
from a13n_harness_ui.model_accounts.usage_cache import UsageSnapshot
from a13n_harness_ui.model_authoring import (
    ModelChoice,
    ModelChoices,
    ModelOptions,
    ModelOptionsRequest,
    ModelRecipeRequest,
    PreparedModelRecipe,
    base_model_pricing,
)
from a13n_harness_ui.model_catalog import ModelCatalogSnapshot
from a13n_harness_ui.model_controls import ModelControlSelection
from a13n_harness_ui.model_providers.google_ai_plan import (
    GoogleAIPlanClient,
    GoogleAIPlanClientStatus,
    GoogleAIPlanInferenceStatus,
    GoogleAIPlanInferenceUpdate,
)
from a13n_harness_ui.page_presence import (
    PRESENCE_REFRESH_SECONDS,
    PRESENCE_TIMEOUT_SECONDS,
    ConversationPage,
    PointerFrame,
    PointerReport,
    PresenceFrame,
    PresencePing,
    PresenceReport,
)
from a13n_harness_ui.pending_prompt import MAX_PROMPT_PARTS, MAX_PROMPT_SKILLS, MAX_PROMPT_TEXT, SOURCE_ID_PATTERN
from a13n_harness_ui.push_models import PushConfiguration, PushSubscriptionInput, PushSubscriptionView, PushTestResult
from a13n_harness_ui.runtime_diagnostics import GcTracker, RuntimeDiagnostics, track_gc
from a13n_harness_ui.saved_output_models import SavedChildOutputPage, SavedOutputTarget, SavedOutputView
from a13n_harness_ui.schedules.webui_routes import register_schedule_routes
from a13n_harness_ui.setup import EnvironmentReadiness, SetupStatus
from a13n_harness_ui.share_models import (
    ShareAccess,
    ShareCreate,
    ShareCreated,
    SharedThreadCreate,
    ShareGrant,
    ShareScope,
    ShareUpdate,
)
from a13n_harness_ui.shared_drafts import (
    DraftCapture,
    DraftCommand,
    DraftFrame,
    DraftSummary,
    NewDraftCreate,
    NewDraftDetail,
    NewDraftPatch,
    NewDraftPromoted,
    NewDraftPromoteRequest,
    NewDraftSummary,
    SharedDraft,
)
from a13n_harness_ui.sharing import GuestToolEvents, forbidden, guest_thread_summary, guest_transcript
from a13n_harness_ui.side import SideCancel, SideDelta, SideEvent, SideFrame, SideQuestion, SideTurn
from a13n_harness_ui.storage.objects import ObjectKind
from a13n_harness_ui.storage.shares import unavailable
from a13n_harness_ui.storage.usage import ThreadUsageView
from a13n_harness_ui.storage.usage_analytics import UsageAnalyticsView, UsageQuery
from a13n_harness_ui.surfaces import (
    BranchPoints,
    BranchRequest,
    ChildControlResult,
    ChildExecutionPage,
    ContextUsageView,
    DecisionBatchView,
    DecisionDeadlineView,
    DecisionExtension,
    DecisionResponseBatch,
    DisplayQuery,
    HostActivitySnapshot,
    InputHistoryPage,
    InputPreviewPage,
    McpInputDeadlineView,
    MemoryFileEntry,
    MemoryFileText,
    MessageEditReceipt,
    MessageEditSelection,
    NewThreadDefaults,
    ProjectDefaultsApply,
    ProjectDefaultsPreview,
    ProjectSummary,
    RootControlResult,
    RootOperationView,
    RootRunReceipt,
    RunModelOverrides,
    SkillCatalogView,
    SkillReference,
    SurfaceModel,
    ThreadActivityPage,
    ThreadActivityView,
    ThreadConfigurationMutationInput,
    ThreadConfigurationResolution,
    ThreadContextClear,
    ThreadDeletionPreview,
    ThreadDetail,
    ThreadFocusSnapshot,
    ThreadGoalCancel,
    ThreadGoalEdit,
    ThreadLookup,
    ThreadMetadataMutation,
    ThreadPage,
    ThreadReadAcknowledgement,
    ThreadSelectorCatalog,
    ThreadSummary,
    ThreadWork,
    ToolExecutionOutputView,
    ToolExecutionResponse,
    ToolExecutionView,
    TranscriptInputPage,
    TranscriptPage,
)
from a13n_harness_ui.thread_files import (
    MAX_ATTACHMENT_BYTES,
    AttachmentUpload,
    ComposerAttachmentReference,
    ComposerInput,
    InputAttachmentReference,
    ThreadAttachment,
)
from a13n_harness_ui.thread_link_models import ThreadLinksView, UnlinkThreadResource
from a13n_harness_ui.update_notices import UpdateChecker, UpdateNotices
from a13n_harness_ui.voice_transport import VoiceCommand, VoiceOwner, VoicePing, register_voice_routes
from a13n_harness_ui.web_notification_origin import browser_submission
from a13n_harness_ui.web_providers import WebProviderCatalogView
from a13n_harness_ui.webui_lifecycle import ErrorResponse, RequestLog, WebUIServer

API_VERSION = "1"
_STATIC = Path(__file__).parent / "static"
AppFactory = Callable[[], AbstractAsyncContextManager[HarnessUiApp]]


class ListenerFeatures(SurfaceModel):
    """Implemented browser facilities, not the eventual workbench roadmap."""

    shared_drafts: Literal[True] = True
    page_presence: Literal[True] = True
    file_manager: Literal["finder", "explorer"] | None = None
    host_files: bool = False
    host_git: bool = False
    host_terminal: bool = False
    browser: bool = False
    browser_viewer: Literal["none", "jpeg", "vnc"] = "none"


class ListenerStatus(SurfaceModel):
    api_version: Literal["1"] = "1"
    version: str
    build_revision: str | None = None
    features: ListenerFeatures = Field(default_factory=ListenerFeatures)
    app: AppStatus
    host: str
    access: Literal["api_key", "dangerous_bypass"]


class CoordinatorUpdate(SurfaceModel):
    auto_followup: bool


class CreateThreadRequest(SurfaceModel):
    coordinator: bool = False
    coordinator_thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    thread_id: str | None = Field(default=None, pattern=r"^thread[-_][0-9a-f]{32}$")
    defaults: NewThreadDefaults | None = None
    acp_options: AcpOptionSelection | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)


class PromptRequest(SurfaceModel):
    parts: tuple[str | InputAttachmentReference, ...] = Field(max_length=MAX_PROMPT_PARTS)
    skill_references: tuple[SkillReference, ...] = Field(default=(), max_length=MAX_PROMPT_SKILLS)
    # Presentation correlation only; never an admission idempotency key.
    source_id: str | None = Field(default=None, pattern=SOURCE_ID_PATTERN)

    @model_validator(mode="after")
    def validate_ordered_input(self) -> PromptRequest:
        if sum(len(part) for part in self.parts if isinstance(part, str)) > MAX_PROMPT_TEXT:
            raise ValueError("Authored input exceeds 256 Ki characters.")
        return self

    def input(self) -> ComposerInput:
        return ComposerInput(
            parts=tuple(
                part if isinstance(part, str) else ComposerAttachmentReference(part.attachment_id)
                for part in self.parts
            ),
            source_id=self.source_id,
        )


class MessageEditRequest(PromptRequest):
    selection: MessageEditSelection


class BotSubmitRequest(BotSubmit):
    draft: DraftCapture | None = None


class SubmitRequest(PromptRequest, ModelControlSelection):
    draft: DraftCapture | None = None
    app_context: tuple[AppContextReference, ...] = Field(default=(), max_length=8)
    mode: Literal["normal", "goal", "worktree"] = "normal"
    environment: EnvironmentSelectionPatch | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=128)


class RetryPromptRequest(SurfaceModel):
    retry_of: str = Field(min_length=1, max_length=80)
    source_id: str | None = Field(default=None, pattern=SOURCE_ID_PATTERN)


class SubmitCommand(RootModel[SubmitRequest | RetryPromptRequest]):
    pass


class RootSteerRequest(PromptRequest):
    draft: DraftCapture | None = None

    @model_validator(mode="after")
    def validate_instruction(self) -> RootSteerRequest:
        if not self.parts:
            raise ValueError("An instruction must not be empty.")
        return self


class SetupApplyRequest(SurfaceModel):
    selection: SetupSelection


class StartEnvdRequest(SurfaceModel):
    computer_use: bool = False


class MacosSettingsRequest(SurfaceModel):
    pane: Literal["screen_recording", "accessibility"]


class StopEnvdRequest(SurfaceModel):
    confirm: Literal[True]


class PreflightRequest(SurfaceModel):
    profile_id: LocalProfileId
    project_path: str | None = Field(default=None, min_length=1, max_length=4096)


class FocusSnapshotFrame(SurfaceModel):
    kind: Literal["snapshot"] = "snapshot"
    snapshot: ThreadFocusSnapshot
    resume_cursor: str | None


class FocusReplayFrame(SurfaceModel):
    kind: Literal["root_stream"] = "root_stream"
    run_id: str
    events: tuple[RootStreamEvent, ...] = Field(min_length=1, max_length=16)


class FocusReadyFrame(SurfaceModel):
    kind: Literal["ready"] = "ready"
    resume_cursor: str


class FocusEventFrame(SurfaceModel):
    kind: Literal["event"] = "event"
    event: LiveEvent
    resume_cursor: str


class ResetFrame(SurfaceModel):
    kind: Literal["reset"] = "reset"
    reason: str


class SummaryOpenFrame(SurfaceModel):
    resumed: bool = False
    kind: Literal["open"] = "open"
    cursor: SummaryCursor
    resume_cursor: str


class SummaryEventFrame(SurfaceModel):
    kind: Literal["invalidation"] = "invalidation"
    event: SummaryInvalidation
    resume_cursor: str


class RealtimeCommand(SurfaceModel):
    version: Literal[1] = 1
    kind: Literal["subscribe", "unsubscribe", "pong"]
    channel: str = Field(default="", max_length=80)
    stream: Literal["summary", "focus", "browser", "side"] = "summary"
    root_thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    after: str | None = Field(default=None, max_length=1024)

    @model_validator(mode="after")
    def _scope(self) -> RealtimeCommand:
        if self.kind != "pong" and not self.channel:
            raise ValueError("A channel identity is required")
        if self.kind == "subscribe" and (self.stream != "summary") != (self.root_thread_id is not None):
            raise ValueError("Thread subscriptions require a root identity")
        return self


class BrowserStateFrame(SurfaceModel):
    kind: Literal["browser_state"] = "browser_state"
    state: BrowserState


class RealtimeFrame(SurfaceModel):
    version: Literal[1] = 1
    channel: str
    frame: (
        FocusSnapshotFrame
        | FocusReplayFrame
        | FocusReadyFrame
        | FocusEventFrame
        | SummaryOpenFrame
        | SummaryEventFrame
        | BrowserStateFrame
        | SideFrame
        | SideDelta
        | ResetFrame
    ) = Field(discriminator="kind")


class RealtimePing(SurfaceModel):
    version: Literal[1] = 1
    kind: Literal["ping"] = "ping"


class StreamCursor(SurfaceModel):
    kind: Literal["focus", "summary"]
    root_thread_id: str | None
    epoch: str = Field(min_length=1, max_length=80)
    sequence: int = Field(ge=0)


def _cursor(kind: Literal["focus", "summary"], root: str | None, epoch: str, sequence: int) -> str:
    return base64.urlsafe_b64encode(
        StreamCursor(kind=kind, root_thread_id=root, epoch=epoch, sequence=sequence).model_dump_json().encode()
    ).decode()


def _parse_cursor(value: str, kind: Literal["focus", "summary"], root: str | None) -> StreamCursor:
    try:
        parsed = StreamCursor.model_validate_json(base64.b64decode(value, altchars=b"-_", validate=True))
        if parsed.kind != kind or parsed.root_thread_id != root:
            raise ValueError("Cursor scope differs")
        return parsed
    except (ValidationError, ValueError, binascii.Error):
        raise HarnessUiError(
            "The stream cursor does not match this subscription.", code="stream_cursor_invalid"
        ) from None


class ErrorBody(SurfaceModel):
    code: str
    message: str


class ErrorEnvelope(SurfaceModel):
    error: ErrorBody


def _error(code: str, message: str, status: int) -> JSONResponse:
    return ErrorResponse(code=code, message=message, status_code=status)


class AccessBoundary:
    """Authenticate before body parsing or App access, without logging secrets."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        api_key: str | None,
        allowed_hosts: frozenset[str],
        allowed_origins: Callable[[], frozenset[str]],
        file_transfers: FileTransfers | None = None,
        app_assets: AppAssetSessions | None = None,
    ) -> None:
        self.app = app
        self.api_key = api_key
        self.allowed_hosts = allowed_hosts
        self.allowed_origins = allowed_origins
        self.file_transfers = file_transfers
        self.app_assets = app_assets

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        request = HTTPConnection(scope)
        interactive = scope["type"] == "websocket"

        async def reject(code: str, message: str, status: int) -> None:
            if interactive:
                await send({"type": "websocket.close", "code": 4403, "reason": message})
            else:
                await _error(code, message, status)(scope, receive, send)

        host = request.url.hostname
        wildcard_ip = False
        if {"0.0.0.0", "::"} & self.allowed_hosts and host is not None:
            try:
                ipaddress.ip_address(host)
                wildcard_ip = True
            except ValueError:
                pass
        scheme = {"ws": "http", "wss": "https"}.get(request.url.scheme, request.url.scheme)
        allowed_origins = self.allowed_origins()
        if host not in self.allowed_hosts and not wildcard_ip and "*" not in allowed_origins:
            try:
                admitted = origin(f"{scheme}://{request.headers.get('host', '')}") in allowed_origins
            except ValueError:
                admitted = False
            if not admitted:
                await reject("host_rejected", "Use a listener address or a configured WebUI origin.", 400)
                return
        if scope["path"] == "/api" or scope["path"].startswith("/api/"):
            incoming_origin = request.headers.get("origin")
            if incoming_origin is not None:
                parsed = urlsplit(incoming_origin)
                if (
                    parsed.scheme != scheme
                    or parsed.netloc != request.headers.get("host")
                    or parsed.path
                    or parsed.query
                    or parsed.fragment
                ):
                    await reject("origin_rejected", "Cross-origin API access is not enabled.", 403)
                    return
            authorization = request.headers.get("authorization", "")
            if (
                not interactive
                # The explicitly registered guest router authenticates its own grants.
                and not scope["path"].startswith("/api/shared/")
                and not (scope["path"] == PAIRING_PATH and scope["method"] == "POST")
                and self.api_key is not None
                and not (self.file_transfers is not None and self.file_transfers.admits(request))
                and not (self.app_assets is not None and self.app_assets.admits(request))
                and not hmac.compare_digest(authorization.encode(), f"Bearer {self.api_key}".encode())
            ):
                await _error("authentication_required", "Enter the API key printed by this server.", 401)(
                    scope, receive, send
                )
                return
        await self.app(scope, receive, send)


def create_webui(
    app_factory: AppFactory,
    *,
    api_key: str | None,
    host: str = "127.0.0.1",
    static_root: Path = _STATIC,
    stopping: Event | None = None,
    no_update_check: bool = False,
) -> FastAPI:
    """Build the adapter; only its ASGI lifespan opens and owns the App."""
    if api_key == "":
        raise ValueError("API key cannot be empty")
    owner: HarnessUiApp | None = None
    gc_tracker: GcTracker | None = None
    checker: UpdateChecker | None = None
    allowed_origins: frozenset[str] = frozenset()
    model_logo_origins = ""
    sandbox_url: str | None = None
    sandbox_error: str | None = None
    stopping = stopping if stopping is not None else Event()
    file_transfers = FileTransfers()
    app_assets = AppAssetSessions()

    @asynccontextmanager
    async def lifespan(_server: FastAPI) -> AsyncGenerator[None]:
        nonlocal owner, gc_tracker, checker, allowed_origins, model_logo_origins, sandbox_url, sandbox_error
        async with AsyncExitStack() as resources:
            tracker = resources.enter_context(track_gc())
            opened = await resources.enter_async_context(app_factory())
            _server.state.shutdown = opened.shutdown
            source = await opened.current_configuration()
            if source is not None and source.document.webui.mcp_apps.enabled:
                sandbox = source.document.webui.mcp_apps.sandbox
                if not ipaddress.ip_address(host).is_loopback and sandbox.public_url is None:
                    raise ValueError("Non-loopback WebUI requires an explicit MCP Apps sandbox public_url.")
                try:
                    sandbox_url = await resources.enter_async_context(serve_sandbox(sandbox))
                except OSError:
                    sandbox_error = "The MCP Apps sandbox could not start. Check its bind address and port, then restart WebUI. The original tool result remains available."
                    get_logger(__name__).warning(sandbox_error)
            allowed_origins = frozenset(source.document.webui.allowed_origins) if source is not None else frozenset()
            model_logo_origins = " ".join(
                sorted(
                    {
                        origin(urlsplit(url)._replace(path="", query="", fragment="").geturl())
                        for url in await opened.model_logo_urls()
                    }
                )
            )
            checker = UpdateChecker(
                opened.data_root,
                __version__,
                install_method="uv_tool" if updater.update_command() else "other",
                enabled=not no_update_check and (source is None or source.document.process.update_check),
            )
            await checker.load()
            plugins = AppWebRuntime(opened, api_key=api_key, configuration_root=opened.configuration_root)
            owner, gc_tracker = opened, tracker
            try:
                async with plugins.open(), mcp_app.lifespan(mcp_app), create_task_group() as tasks:
                    opened.app_runtime = plugins
                    await plugins.inventory()  # Resolve surface diagnostics before the initial status read.
                    if checker.enabled:
                        tasks.start_soon(checker.run)
                    try:
                        yield
                    finally:
                        tasks.cancel_scope.cancel()
            finally:
                opened.app_runtime = None
                app_assets.revoke_all()
                owner, gc_tracker = None, None
                checker = None
                allowed_origins = frozenset()
                sandbox_url = None
                sandbox_error = None

    def app() -> HarnessUiApp:
        if owner is None:
            raise HarnessUiError("The WebUI server is not ready.", code="app_not_ready")
        return owner

    from a13n_harness_ui.management_mcp import build_management_mcp

    mcp_app = build_management_mcp(lambda: app().thread_tools())

    server = FastAPI(
        title="Harness UI",
        version=API_VERSION,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        # Observe requests at the Host boundary; FastAPI sees raw queries before credential redaction.
        telemetry={"metrics": False, "tracing": False, "logs": False, "auto_configure": False},
    )
    server.state.shutdown = None
    ipaddress.ip_address(host)
    # Wildcard binds accept IP literals, never arbitrary DNS names.
    hosts = frozenset({host, "localhost", "127.0.0.1", "::1"})
    server.add_middleware(
        AccessBoundary,
        api_key=api_key,
        allowed_hosts=hosts,
        allowed_origins=lambda: allowed_origins,
        file_transfers=file_transfers,
        app_assets=app_assets,
    )
    server.add_middleware(RequestLog)
    server.mount("/api/automation", mcp_app)

    def plugin_runtime() -> AppWebRuntime:
        runtime = app().app_runtime
        if runtime is None:
            raise HarnessUiError("The App Plugin runtime is not ready.", code="app_not_ready")
        return runtime

    async def dispatch_plugin(scope: Scope, receive: Receive, send: Send) -> None:
        await plugin_runtime().dispatch(scope, receive, send)

    server.mount("/api/apps", dispatch_plugin)

    @server.get("/api/app-plugins", response_class=RedirectResponse, status_code=307, include_in_schema=False)
    async def app_plugins_redirect() -> RedirectResponse:
        # The trailing slash is part of the deliberately narrow cookie path.
        return RedirectResponse("app-plugins/")

    @server.get("/api/app-plugins/", response_model=AppInventory)
    async def app_plugins(request: Request, response: Response) -> AppInventory:
        inventory = await plugin_runtime().inventory()
        response.headers["Cache-Control"] = "private, no-store"
        if api_key is not None:
            app_assets.issue(request, response)
        return inventory

    @server.post("/api/app-plugins/session/clear", status_code=204)
    async def clear_app_asset_session(request: Request) -> Response:
        response = Response(status_code=204, headers={"Cache-Control": "private, no-store"})
        app_assets.clear(request, response)
        return response

    @server.api_route(
        "/api/app-plugins/{app_id}/assets/{version}/{filename:path}", methods=["GET", "HEAD"], include_in_schema=False
    )
    async def app_asset(app_id: str, version: str, filename: str, request: Request) -> Response:
        if api_key is not None and not app_assets.admits(request):
            return _error("authentication_required", "Open an owner App asset session first.", 401)
        return plugin_runtime().asset(app_id, version, filename)

    register_voice_routes(server, lambda: app().voice(), api_key)
    register_connector_routes(server, app)

    @server.get("/api/bot", response_model=BotSnapshot)
    async def bot_status() -> BotSnapshot:
        return await app().bot().snapshot()

    @server.get("/api/bot/messages", response_model=BotMessagesPage)
    async def bot_messages(
        before: Annotated[str | None, Query(max_length=128)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> BotMessagesPage:
        return await app().bot().messages(before=before, limit=limit)

    @server.get("/api/bot/notes", response_model=BotNotesPage)
    async def bot_notes(
        limit: int = Query(default=20, ge=1, le=100), offset: int = Query(default=0, ge=0)
    ) -> BotNotesPage:
        return await app().bot().list_notes(limit=limit, offset=offset)

    @server.get("/api/bot/notes/{thread_id}", response_model=BotNote)
    async def bot_note(thread_id: str) -> BotNote:
        return await app().bot().notes.read(caller=BOT_THREAD_ID, thread_id=thread_id)

    @server.post(
        "/api/bot/inputs",
        response_model=BotInput,
        openapi_extra=_body(BotSubmitRequest),
        dependencies=[Depends(browser_submission)],
    )
    async def bot_submit(request: Request) -> BotInput:
        document = await _document(request, BotSubmitRequest)
        accepted = await app().submit_bot_input(
            BotSubmit(input_id=document.input_id, text=document.text, parts=document.parts), draft=document.draft
        )
        await app().inbox().acknowledge_owner_input(BOT_THREAD_ID, through=accepted.created_at)
        return accepted

    @server.post("/api/bot/pause", response_model=BotSnapshot, openapi_extra=_body(BotPause))
    async def bot_pause(request: Request) -> BotSnapshot:
        command = await _document(request, BotPause)
        return await app().bot().pause(command.paused)

    @server.get("/api/inbox", response_model=InboxPage)
    async def inbox_items(
        state: Literal["open", "done"] = "open",
        before: Annotated[str | None, Query(max_length=80)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> InboxPage:
        return await app().inbox().page(state=state, before=before, limit=limit)

    @server.get("/api/inbox/threads/{thread_id}", response_model=tuple[ThreadInboxPost, ...])
    async def thread_inbox_posts(thread_id: str) -> tuple[ThreadInboxPost, ...]:
        return await app().inbox().thread_posts(thread_id)

    @server.post(
        "/api/inbox/threads/{thread_id}/mark-read", status_code=204, openapi_extra=_body(ThreadInboxMarkReadRequest)
    )
    async def thread_inbox_mark_read(thread_id: str, request: Request) -> Response:
        document = await _document(request, ThreadInboxMarkReadRequest)
        await app().inbox().mark_thread_read(thread_id, item_ids=document.item_ids)
        return Response(status_code=204)

    @server.post("/api/inbox/mark-read", status_code=204, openapi_extra=_body(InboxMarkReadRequest))
    async def inbox_mark_read(request: Request) -> Response:
        document = await _document(request, InboxMarkReadRequest)
        await app().inbox().mark_group_read(document.group)
        return Response(status_code=204)

    @server.post("/api/inbox/mark-done", status_code=204, openapi_extra=_body(InboxMarkDoneRequest))
    async def inbox_mark_done(request: Request) -> Response:
        document = await _document(request, InboxMarkDoneRequest)
        await app().inbox().mark_group_done(document.group)
        return Response(status_code=204)

    @server.patch("/api/inbox/{item_id}", response_model=InboxItem, openapi_extra=_body(InboxItemMutation))
    async def inbox_update(item_id: str, request: Request) -> InboxItem:
        return await app().inbox().update(item_id, await _document(request, InboxItemMutation))

    @server.get("/api/inbox/{item_id}/location", response_model=InboxLocation)
    async def inbox_location(item_id: str) -> InboxLocation:
        return await app().inbox().location(item_id)

    @server.middleware("http")
    async def response_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path == "/api/app-plugins" or request.url.path.startswith("/api/app-plugins/"):
            response.headers["Cache-Control"] = "private, no-store"
        elif request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @server.exception_handler(HarnessUiError)
    async def app_error(request: Request, exc: HarnessUiError) -> JSONResponse:
        code = exc.code
        status = 409 if "conflict" in code or "stale" in code or "preflight_required" in code else 400
        route = request.scope.get("route")
        display = isinstance(route, APIRoute) and route.name in {"thread_display", "thread_display_content"}
        if display and code == "thread_history_continuation_changed":
            status = 409
        elif display and code == "thread_missing":
            status = 404
        elif code in {"request_too_large", "host_files_too_large", "host_git_too_large"}:
            status = 413
        elif code in {
            "browser_disabled",
            "browser_full_control_required",
            "browser_thread_unavailable",
            "host_files_disabled",
            "host_files_permission_denied",
            "host_files_transfer_expired",
            "host_git_disabled",
            "host_terminal_disabled",
            "host_git_permission_denied",
        }:
            status = 403
        elif code in {
            "host_files_partial_failure",
            "thread_run_active",
            "schedule_busy",
            "schedule_active",
            "thread_archived",
            "thread_exists",
            "thread_interaction_expired",
            "thread_edit_stop_timeout",
            "thread_edit_stop_failed",
            "thread_delete_stop_timeout",
            "thread_workers_conflict",
            "side_turn_conflict",
            "side_session_stale",
            "side_parent_archived",
            "draft_already_promoted",
            "draft_discarded",
            "draft_promoted_thread_deleted",
        }:
            status = 409
        elif code in {
            "browser_human_control",
            "browser_observation_required",
            "browser_reference_expired",
            "browser_access_expired",
        }:
            status = 409
        elif code in {"browser_runtime_unavailable", "browser_runtime_not_ready", "connector_runtime_unavailable"}:
            status = 503
        elif code == "browser_limit":
            status = 429
        elif code == "host_files_io_error":
            status = 500
        elif code in {"device_authentication_failed", "device_revoked", "device_pairing_rejected"}:
            status = 403
        elif code == "share_unavailable":
            status = 401
        elif code == "share_forbidden":
            status = 403
        elif code == "device_pairing_capacity":
            status = 429
        elif code in {
            "app_not_ready",
            "schedule_unavailable",
            "app_stopping",
            "host_git_unavailable",
            "host_terminal_unavailable",
            "update_check_failed",
        }:
            status = 503
        elif code in {"model_provider_unavailable", "external_response_invalid"}:
            status = 422
        elif code == "host_git_timeout":
            status = 504
        elif code in {
            "connector_missing",
            "connector_setup_missing",
            "tool_execution_unavailable",
            "draft_missing",
            "display_content_missing",
        } or code.endswith("not_found"):
            status = 404
        return _error(code, str(exc), status)

    @server.exception_handler(AccountStoreError)
    async def account_error(_request: Request, exc: AccountStoreError) -> JSONResponse:
        return _error(exc.code, str(exc), 400)

    @server.exception_handler(RequestValidationError)
    async def query_error(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return _error("request_invalid", "Query does not match the API schema.", 422)

    @server.get("/healthz", include_in_schema=False)
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})

    @server.get("/readyz", include_in_schema=False)
    async def ready() -> JSONResponse:
        # Missing model configuration does not block setup or App access.
        available = owner is not None and owner.state is AppState.ready
        return JSONResponse(
            {"status": "ready" if available else "not_ready"},
            status_code=200 if available else 503,
            headers={"Cache-Control": "no-store"},
        )

    @server.get("/api/push/configuration", response_model=PushConfiguration)
    async def push_configuration() -> PushConfiguration:
        return await app().push_configuration()

    @server.put(
        "/api/push/subscription", response_model=PushSubscriptionView, openapi_extra=_body(PushSubscriptionInput)
    )
    async def subscribe_push(request: Request) -> PushSubscriptionView:
        return await app().subscribe_push(await _document(request, PushSubscriptionInput))

    @server.delete("/api/push/subscriptions/{subscription_id}", status_code=204)
    async def unsubscribe_push(subscription_id: str) -> Response:
        await app().unsubscribe_push(subscription_id)
        return Response(status_code=204)

    @server.post("/api/push/subscriptions/{subscription_id}/activity", status_code=204)
    async def record_push_activity(subscription_id: str) -> Response:
        await app().record_push_activity(subscription_id)
        return Response(status_code=204)

    @server.post("/api/push/subscriptions/{subscription_id}/test", response_model=PushTestResult)
    async def test_push(subscription_id: str) -> PushTestResult:
        return await app().test_push(subscription_id)

    @server.post("/api/shares", response_model=ShareCreated, openapi_extra=_body(ShareCreate))
    async def create_share(request: Request) -> ShareCreated:
        return await app().sharing.create(await _document(request, ShareCreate))

    @server.get("/api/shares", response_model=tuple[ShareGrant, ...])
    async def list_shares(
        scope: ShareScope, target_id: Annotated[str, Query(min_length=1, max_length=128)]
    ) -> tuple[ShareGrant, ...]:
        return await app().sharing.list(scope, target_id)

    @server.patch("/api/shares/{share_id}", response_model=ShareGrant, openapi_extra=_body(ShareUpdate))
    async def update_share(share_id: str, request: Request) -> ShareGrant:
        command = await _document(request, ShareUpdate)
        return await app().sharing.update(share_id, command.permission)

    @server.delete("/api/shares/{share_id}", status_code=204)
    async def revoke_share(share_id: str) -> Response:
        await app().sharing.revoke(share_id)
        return Response(status_code=204)

    def local_computer_owner(connection: HTTPConnection) -> bool:
        local_hosts = {"127.0.0.1", "::1", "localhost"}
        return (
            app().shares_computer
            and host in local_hosts
            and connection.url.hostname in local_hosts
            and connection.client is not None
            and connection.client.host in local_hosts
            and not any(name == "forwarded" or name.startswith("x-forwarded-") for name in connection.headers)
        )

    def local_file_manager(request: Request) -> FileManager | None:
        return platform_file_manager() if local_computer_owner(request) else None

    @server.get("/api/status", response_model=ListenerStatus)
    async def status(request: Request) -> ListenerStatus:
        return ListenerStatus(
            version=__version__,
            build_revision=os.environ.get("A13N_HARNESS_UI_BUILD_REVISION"),
            app=await app().status(),
            features=ListenerFeatures(
                file_manager=local_file_manager(request),
                host_files=app().shares_computer,
                host_git=app().host_git_available,
                host_terminal=app().host_terminal_available,
                browser=app().browser_available,
                browser_viewer=app().browsers().features.viewer if app().browser_available else "none",
            ),
            host=host,
            access="api_key" if api_key is not None else "dangerous_bypass",
        )

    @server.get("/api/diagnostics/runtime", response_model=RuntimeDiagnostics)
    async def runtime_diagnostics() -> RuntimeDiagnostics:
        if gc_tracker is None:
            raise HarnessUiError("The WebUI server is not ready.", code="app_not_ready")
        return await app().runtime_diagnostics(gc_tracker)

    @server.get("/api/update-notices", response_model=UpdateNotices)
    async def update_notices() -> UpdateNotices:
        if checker is None:
            raise HarnessUiError("The WebUI server is not ready.", code="app_not_ready")
        return checker.snapshot

    @server.post(
        "/api/update-notices/check",
        response_model=UpdateNotices,
        responses={503: {"model": ErrorEnvelope, "description": "Release check unavailable"}},
    )
    async def check_update_notices() -> UpdateNotices:
        current_checker = checker
        if current_checker is None:
            raise HarnessUiError("The WebUI server is not ready.", code="app_not_ready")
        if not await current_checker.check_now():
            raise HarnessUiError("Could not check for updates.", code="update_check_failed")
        return current_checker.snapshot

    @server.get("/api/presence", response_model=PresenceFrame)
    async def presence(participant_id: Annotated[str | None, Query(max_length=80)] = None) -> PresenceFrame:
        return await app().page_presence_snapshot(participant_id)

    @server.post(PAIRING_PATH, response_model=PairingResponse, openapi_extra=_body(PairingRequest))
    async def pair_device(request: Request) -> PairingResponse:
        authorization = request.headers.get("authorization", "")
        if request.query_params or not authorization.startswith("Bearer "):
            raise HarnessUiError("An envd pairing credential is required.", code="device_authentication_failed")
        try:
            credential_digest(authorization[7:])
        except ValueError:
            raise HarnessUiError("Invalid envd pairing credential.", code="device_authentication_failed") from None
        return await app().pair_device(await _document(request, PairingRequest), authorization[7:])

    @server.get("/api/device-pairings")
    async def device_pairings() -> tuple[PairingChallenge, ...]:
        return await app().pending_device_pairings()

    @server.post("/api/device-pairings/{pairing_id}/approve")
    async def approve_device_pairing(pairing_id: str) -> DeviceSummary:
        return await app().approve_device_pairing(pairing_id)

    @server.post("/api/device-pairings/{pairing_id}/reject", status_code=204)
    async def reject_device_pairing(pairing_id: str) -> Response:
        await app().reject_device_pairing(pairing_id)
        return Response(status_code=204)

    @server.post("/api/devices/{device_id}/revoke")
    async def revoke_device(device_id: str) -> DeviceSummary:
        return await app().revoke_device(device_id)

    @server.get("/api/environment-monitoring")
    async def environment_monitoring() -> MonitoringCatalog:
        return await app().environment_monitoring()

    @server.get("/api/environment-monitoring/{target_id}")
    async def environment_metrics(target_id: str) -> MonitoringDetail:
        return await app().environment_metrics(target_id)

    @server.get("/api/devices")
    async def devices() -> tuple[DeviceSummary, ...]:
        return await app().list_devices()

    @server.get("/api/devices/{device_id}")
    async def device_info(device_id: str) -> DeviceInfo:
        return await app().device_info(device_id)

    @server.get("/api/devices/{device_id}/directories")
    async def device_directories(
        device_id: str,
        path: Annotated[str | None, Query(max_length=4096)] = None,
        offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
    ) -> DirectoryListResult:
        return await app().device_directories(device_id, path=path, offset=offset, limit=limit)

    @server.get("/api/devices/{device_id}/browser")
    async def device_browser_status(device_id: str) -> DeviceBrowserStatus:
        return await app().device_browser_status(device_id)

    @server.get("/api/threads/{thread_id}/device-browsers")
    async def thread_device_browser_status(thread_id: str) -> tuple[DeviceBrowserStatus, ...]:
        return await app().thread_device_browser_status(thread_id)

    @server.post("/api/devices/{device_id}/browser/prepare", openapi_extra=_body(DeviceBrowserPrepare))
    async def prepare_device_browser(device_id: str, request: Request) -> DeviceBrowserStatus:
        return await app().prepare_device_browser(device_id, await _document(request, DeviceBrowserPrepare))

    @server.post("/api/devices/{device_id}/browser/stop", openapi_extra=_body(DeviceBrowserStop))
    async def stop_device_browser(device_id: str, request: Request) -> DeviceBrowserStatus:
        return await app().stop_device_browser(device_id, (await _document(request, DeviceBrowserStop)).action)

    @server.websocket("/api/devices/{device_id}/connect")
    async def connect_device(socket: WebSocket, device_id: str) -> None:
        # Device carriers authenticate at upgrade, never through human login or
        # query parameters. Browser-facing APIs never return this credential.
        authorization = socket.headers.getlist("authorization")
        protocols = tuple(socket.scope.get("subprotocols", ()))
        if (
            socket.query_params
            or len(authorization) != 1
            or not authorization[0].startswith("Bearer ")
            or protocols not in (("eip.v1",), (CDP_SUBPROTOCOL,))
        ):
            await socket.close(code=4403)
            return
        credential = authorization[0][7:]
        if protocols == (CDP_SUBPROTOCOL,):
            tokens = socket.headers.getlist(CDP_TUNNEL_TOKEN_HEADER)
            if len(tokens) != 1 or len(tokens[0]) != 43:
                await socket.close(code=4403)
                return
            try:
                pending = await app().claim_device_browser_tunnel(device_id, credential, tokens[0])
            except HarnessUiError:
                pending = None
            if pending is None:
                await socket.close(code=4403)
                return
            await socket.accept(subprotocol=CDP_SUBPROTOCOL)
            connection = DeviceWebSocket(socket)
            try:
                await app().serve_device_browser_tunnel(pending, connection)
            finally:
                with CancelScope(shield=True):
                    await connection.close()
            return
        try:
            attachment = await app().authenticate_device_attachment(device_id, credential)
        except HarnessUiError:
            await socket.close(code=4403)
            return
        await socket.accept(subprotocol="eip.v1")
        connection = DeviceWebSocket(socket)
        try:
            await app().attach_device(attachment, connection)
        finally:
            with CancelScope(shield=True):
                await connection.close()

    async def authenticate_browser(socket: WebSocket) -> bool:
        share_id = socket.path_params.get("share_id")
        if not isinstance(share_id, str):
            return await authenticate_interactive(socket, api_key)

        async def validate(key: str) -> None:
            await app().sharing.authenticate(share_id, key)

        return await authenticate_interactive(socket, None, validate=validate)

    async def guest_check(socket: WebSocket, thread_id: str | None = None, *, prompt: bool = False) -> None:
        share_id = socket.path_params.get("share_id")
        if isinstance(share_id, str):
            if thread_id is None:
                await app().sharing.active(share_id, prompt=prompt)
            else:
                await app().sharing.thread(share_id, thread_id, prompt=prompt)

    async def guard_guest(
        socket: WebSocket, delivery: InteractiveOutput, check: Callable[[], Awaitable[None]], cancel: CancelScope
    ) -> None:
        if "share_id" not in socket.path_params:
            return
        while not delivery.closed:
            try:
                await check()
            except HarnessUiError as exc:
                await delivery.close(
                    code=4403 if exc.code == "share_forbidden" else 4401, reason="Sharing access changed"
                )
                cancel.cancel()
                return
            await sleep(1)

    @server.websocket("/api/shared/{share_id}/presence/connect")
    @server.websocket("/api/presence/connect")
    async def connect_presence(socket: WebSocket) -> None:
        if not await authenticate_browser(socket):
            return
        delivery = InteractiveOutput(socket)
        try:
            directory = app().page_presence()
            participant = directory.attach()
        except HarnessUiError as exc:
            await delivery.send(ErrorEnvelope(error=ErrorBody(code=exc.code, message=str(exc))))
            await delivery.close(code=4404)
            return
        try:
            async with create_task_group() as group:

                async def output() -> None:
                    previous: PresenceFrame | None = None
                    heartbeat = current_time()
                    while True:
                        changed = directory.changed
                        if directory.closed:
                            frame = PresenceFrame(participant_id=participant, participants=(), closed=True)
                        else:
                            frame = await app().page_presence_snapshot(participant)
                        if "share_id" in socket.path_params:
                            allowed = set(frame.same_page_participant_ids) | {participant}
                            frame = frame.model_copy(
                                update={
                                    "participants": tuple(p for p in frame.participants if p.participant_id in allowed)
                                }
                            )
                        if frame != previous or frame.closed:
                            await delivery.send(frame)
                            previous = frame
                            heartbeat = current_time() + PRESENCE_REFRESH_SECONDS
                        elif current_time() >= heartbeat:
                            await delivery.send(PresencePing())
                            heartbeat = current_time() + PRESENCE_REFRESH_SECONDS
                        if frame.closed:
                            await delivery.close()
                            group.cancel_scope.cancel()
                            return
                        with move_on_after(max(0, heartbeat - current_time())):
                            await changed.wait()

                async def pointer_output() -> None:
                    previous: PointerFrame | None = None
                    while not directory.closed:
                        changed = directory.pointer_changed
                        own = directory.participants.get(participant)
                        if own is not None and own.pointer_enabled:
                            frame = directory.pointer_snapshot(participant)
                            if frame != previous:
                                await delivery.send(frame)
                                previous = frame
                        with move_on_after(1):
                            await changed.wait()
                        # Coalesce latest positions, without a queue or resource I/O.
                        await sleep(0.05)

                async def check_presence() -> None:
                    own = directory.participants.get(participant)
                    focus = own.focus if own is not None else None
                    await guest_check(
                        socket,
                        focus.target.thread_id
                        if focus is not None and isinstance(focus.target, ConversationPage)
                        else None,
                    )

                group.start_soon(guard_guest, socket, delivery, check_presence, group.cancel_scope)
                group.start_soon(output)
                group.start_soon(pointer_output)
                try:
                    while True:
                        try:
                            with fail_after(PRESENCE_TIMEOUT_SECONDS):
                                raw = await receive_text(socket, limit=16384)
                            payload = json.loads(raw)
                            if isinstance(payload, dict) and payload.get("kind") == "pointer":
                                pointer = PointerReport.model_validate(payload)
                                await guest_check(socket, pointer.target.thread_id)
                                directory.report_pointer(participant, pointer)
                            else:
                                report = PresenceReport.model_validate(payload)
                                if "share_id" in socket.path_params and report.focus is not None:
                                    if not isinstance(report.focus.target, ConversationPage):
                                        raise forbidden()
                                    await guest_check(socket, report.focus.target.thread_id)
                                await app().report_page_presence(participant, report)
                        except (ValidationError, ValueError):
                            await delivery.send(
                                ErrorEnvelope(
                                    error=ErrorBody(code="presence_invalid", message="Invalid page presence report.")
                                )
                            )
                        except HarnessUiError as exc:
                            await delivery.send(ErrorEnvelope(error=ErrorBody(code=exc.code, message=str(exc))))
                except TimeoutError:
                    await delivery.close(code=4408, reason="Presence report timed out")
                except WebSocketDisconnect:
                    pass
                finally:
                    group.cancel_scope.cancel()
        except* (WebSocketDisconnect, TimeoutError):
            pass
        finally:
            directory.detach(participant)

    @server.post(
        "/api/threads/{thread_id}/apps/open", response_model=AppPresentation, openapi_extra=_body(AppReference)
    )
    async def open_mcp_app(thread_id: str, request: Request) -> AppPresentation:
        if sandbox_error is not None:
            raise HarnessUiError(sandbox_error, code="mcp_apps_sandbox_unavailable")
        if sandbox_url is None:
            raise HarnessUiError("MCP Apps sandbox is disabled. Enable it and restart WebUI.", code="mcp_apps_disabled")
        sandbox_origin = origin(sandbox_url.removesuffix("/sandbox.html"))
        if sandbox_origin == origin(str(request.base_url)):
            raise HarnessUiError("MCP Apps require a separate sandbox origin.", code="mcp_apps_origin_invalid")
        result = await app().open_mcp_app(thread_id, await _document(request, AppReference))
        return result.model_copy(update={"sandbox_url": sandbox_url})

    @server.get("/api/threads/{thread_id}/mcp/integrations", response_model=tuple[McpIntegrationView, ...])
    async def mcp_status(thread_id: str) -> tuple[McpIntegrationView, ...]:
        return await app().mcp_status(thread_id)

    @server.post("/api/threads/{thread_id}/mcp/integrations/{server_id}/close", status_code=204)
    async def close_mcp_integration(thread_id: str, server_id: str) -> Response:
        await app().close_mcp_integration(thread_id, server_id)
        return Response(status_code=204)

    @server.get("/api/threads/{thread_id}/mcp/inputs", response_model=tuple[McpInputRequestView, ...])
    async def mcp_inputs(thread_id: str) -> tuple[McpInputRequestView, ...]:
        return await app().mcp_input_requests(thread_id)

    @server.post(
        "/api/threads/{thread_id}/mcp/inputs/{request_id}/response",
        response_model=McpInputRequestView,
        openapi_extra=_body(McpInputResponse),
    )
    async def respond_mcp_input(thread_id: str, request_id: str, request: Request) -> McpInputRequestView:
        return await app().respond_mcp_input(thread_id, request_id, await _document(request, McpInputResponse))

    @server.post("/api/threads/{thread_id}/mcp/inputs/{request_id}/extend", response_model=McpInputDeadlineView)
    async def extend_mcp_input(thread_id: str, request_id: str) -> McpInputDeadlineView:
        return await app().extend_mcp_input(thread_id, request_id)

    @server.post("/api/threads/{thread_id}/apps/activate", response_model=AppView, openapi_extra=_body(AppReference))
    async def activate_mcp_app(thread_id: str, request: Request) -> AppView:
        return await app().activate_mcp_app(thread_id, await _document(request, AppReference))

    @server.post(
        "/api/threads/{thread_id}/apps/{view_id}/tools",
        response_model=AppOperation,
        openapi_extra=_body(AppToolRequest),
    )
    async def call_mcp_app_tool(thread_id: str, view_id: str, request: Request) -> AppOperation:
        return await app().call_mcp_app_tool(thread_id, view_id, await _document(request, AppToolRequest))

    @server.post(
        "/api/threads/{thread_id}/apps/{view_id}/resources/read",
        response_model=dict[str, JsonValue],
        openapi_extra=_body(AppResourceRequest),
    )
    async def read_mcp_app_resource(thread_id: str, view_id: str, request: Request) -> dict[str, JsonValue]:
        return await app().read_mcp_app_resource(thread_id, view_id, await _document(request, AppResourceRequest))

    @server.get("/api/threads/{thread_id}/apps/{view_id}/operations/{request_key}", response_model=AppOperation)
    async def get_mcp_app_operation(thread_id: str, view_id: str, request_key: str) -> AppOperation:
        return await app().get_mcp_app_operation(thread_id, view_id, request_key)

    @server.post(
        "/api/threads/{thread_id}/apps/{view_id}/operations/{request_key}/decision",
        response_model=AppOperation,
        openapi_extra=_body(AppDecision),
    )
    async def decide_mcp_app_operation(
        thread_id: str, view_id: str, request_key: str, request: Request
    ) -> AppOperation:
        decision = await _document(request, AppDecision)
        return await app().decide_mcp_app_operation(thread_id, view_id, request_key, approve=decision.approve)

    @server.post(
        "/api/threads/{thread_id}/apps/{view_id}/messages",
        response_model=AppMessageReceipt,
        openapi_extra=_body(AppMessageRequest),
        dependencies=[Depends(browser_submission)],
    )
    async def send_mcp_app_message(thread_id: str, view_id: str, request: Request) -> AppMessageReceipt:
        return await app().send_mcp_app_message(thread_id, view_id, await _document(request, AppMessageRequest))

    @server.get("/api/threads/{thread_id}/apps/{view_id}/messages/{request_key}", response_model=AppMessageReceipt)
    async def get_mcp_app_message(thread_id: str, view_id: str, request_key: str) -> AppMessageReceipt:
        return await app().get_mcp_app_message(thread_id, view_id, request_key)

    @server.put(
        "/api/threads/{thread_id}/apps/{view_id}/context",
        response_model=AppContext,
        openapi_extra=_body(AppContextUpdate),
    )
    async def update_mcp_app_context(thread_id: str, view_id: str, request: Request) -> AppContext:
        return await app().update_mcp_app_context(thread_id, view_id, await _document(request, AppContextUpdate))

    @server.delete("/api/threads/{thread_id}/apps/{view_id}/context", status_code=204)
    async def discard_mcp_app_context(thread_id: str, view_id: str) -> Response:
        await app().discard_mcp_app_context(thread_id, view_id)
        return Response(status_code=204)

    @server.delete("/api/threads/{thread_id}/apps/{view_id}", status_code=204)
    async def close_mcp_app_view(thread_id: str, view_id: str) -> Response:
        await app().close_mcp_app_view(thread_id, view_id)
        return Response(status_code=204)

    @server.get("/api/drafts", response_model=tuple[DraftSummary, ...])
    async def list_unsent_drafts() -> tuple[DraftSummary, ...]:
        return await app().list_unsent_drafts()

    @server.get("/api/new-drafts", response_model=tuple[NewDraftSummary, ...])
    async def list_new_drafts() -> tuple[NewDraftSummary, ...]:
        return await app().list_new_drafts()

    # Draft defaults round-trip into requests where omission means inheritance and null can clear a choice.
    @server.post(
        "/api/new-drafts",
        response_model=NewDraftDetail,
        response_model_exclude_unset=True,
        responses={201: {"model": NewDraftDetail, "description": "Draft created"}},
        openapi_extra=_body(NewDraftCreate),
    )
    async def create_new_draft(request: Request, response: Response) -> NewDraftDetail:
        command = await _document(request, NewDraftCreate, max_bytes=1_500_000)
        try:
            detail, created = await app().create_new_draft(command)
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="draft_invalid") from exc
        response.status_code = 201 if created else 200
        return detail

    @server.get("/api/new-drafts/{draft_id}", response_model=NewDraftDetail, response_model_exclude_unset=True)
    async def get_new_draft(draft_id: str) -> NewDraftDetail:
        return await app().get_new_draft(draft_id)

    @server.patch(
        "/api/new-drafts/{draft_id}",
        response_model=NewDraftDetail,
        response_model_exclude_unset=True,
        openapi_extra=_body(NewDraftPatch),
    )
    async def update_new_draft(draft_id: str, request: Request) -> NewDraftDetail:
        patch = await _document(request, NewDraftPatch)
        try:
            return await app().update_new_draft(draft_id, patch)
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="draft_invalid") from exc

    @server.delete("/api/new-drafts/{draft_id}", status_code=204)
    async def discard_new_draft(draft_id: str) -> Response:
        await app().discard_new_draft(draft_id)
        return Response(status_code=204)

    @server.post(
        "/api/new-drafts/{draft_id}/attachments",
        response_model=ThreadAttachment,
        status_code=201,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def upload_new_draft_attachment(
        draft_id: str, request: Request, name: Annotated[str, Query(min_length=1, max_length=255)]
    ) -> ThreadAttachment:
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_ATTACHMENT_BYTES:
                raise HarnessUiError("Attachment exceeds 10 MiB.", code="request_too_large")
            data.extend(chunk)
        media_type = request.headers.get("content-type", "").split(";", 1)[0]
        try:
            return await app().stage_new_draft_attachment(
                draft_id=draft_id,
                upload=AttachmentUpload(
                    name, bytes(data), media_type if media_type and media_type != "application/octet-stream" else None
                ),
            )
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="attachment_invalid") from exc

    @server.get(
        "/api/new-drafts/{draft_id}/attachments/{attachment_id}/metadata",
        response_model=ThreadAttachment,
    )
    async def new_draft_attachment_metadata(draft_id: str, attachment_id: str) -> ThreadAttachment:
        try:
            attachment, _ = await app().read_new_draft_attachment(draft_id=draft_id, attachment_id=attachment_id)
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="attachment_invalid") from exc
        return attachment

    @server.get("/api/new-drafts/{draft_id}/attachments/{attachment_id}")
    async def download_new_draft_attachment(draft_id: str, attachment_id: str) -> Response:
        try:
            attachment, data = await app().read_new_draft_attachment(draft_id=draft_id, attachment_id=attachment_id)
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="attachment_invalid") from exc
        return Response(
            data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(attachment.name, safe='')}",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @server.post(
        "/api/new-drafts/{draft_id}/promote",
        response_model=NewDraftPromoted,
        responses={201: {"model": NewDraftPromoted, "description": "Thread created"}},
        openapi_extra=_body(NewDraftPromoteRequest),
    )
    async def promote_new_draft(draft_id: str, request: Request, response: Response) -> NewDraftPromoted:
        body = await _document(request, NewDraftPromoteRequest)
        promoted = await app().promote_new_draft(draft_id, body)
        response.status_code = 201 if promoted.created_now else 200
        return promoted

    async def draft_socket(
        socket: WebSocket,
        editor: AbstractAsyncContextManager[tuple[SharedDraft, str]],
        edit: Callable[[str, DraftCommand], Awaitable[None]],
        *,
        include_options: bool,
        authorize: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        delivery = InteractiveOutput(socket)
        editors = AsyncExitStack()
        try:
            try:
                if authorize is not None:
                    await authorize()
                draft, participant = await editors.enter_async_context(editor)
            except HarnessUiError as exc:
                await delivery.send(ErrorEnvelope(error=ErrorBody(code=exc.code, message=str(exc))))
                await delivery.close(code=4404)
                return

            async with create_task_group() as group:

                async def output() -> None:
                    while True:
                        changed = draft.changed
                        frame = draft.frame(participant, include_options=include_options)
                        await delivery.send(frame)
                        if frame.closed:
                            await delivery.close()
                            group.cancel_scope.cancel()
                            return
                        while not changed.is_set():
                            with move_on_after(1):
                                await changed.wait()
                            draft.expire_presence()

                if authorize is not None:
                    group.start_soon(guard_guest, socket, delivery, authorize, group.cancel_scope)
                group.start_soon(output)
                try:
                    while True:
                        try:
                            command = DraftCommand.model_validate_json(await receive_text(socket, limit=710_000))
                            if authorize is not None:
                                await authorize()
                            await edit(participant, command)
                        except (ValidationError, ValueError):
                            await delivery.send(
                                ErrorEnvelope(
                                    error=ErrorBody(
                                        code="draft_invalid",
                                        message="Invalid shared draft; local edits were not accepted.",
                                    )
                                )
                            )
                        except HarnessUiError as exc:
                            await delivery.send(ErrorEnvelope(error=ErrorBody(code=exc.code, message=str(exc))))
                except WebSocketDisconnect:
                    pass
                finally:
                    group.cancel_scope.cancel()
        except* (WebSocketDisconnect, TimeoutError):
            pass
        finally:
            with CancelScope(shield=True):
                await editors.aclose()

    @server.websocket("/api/new-drafts/{draft_id}/connect")
    async def connect_new_draft(socket: WebSocket, draft_id: str) -> None:
        if not await authenticate_browser(socket):
            return

        async def edit(participant: str, command: DraftCommand) -> None:
            await app().edit_new_draft(draft_id, participant, command)

        await draft_socket(socket, app().new_draft_editor(draft_id), edit, include_options=True)

    @server.websocket("/api/shared/{share_id}/threads/{thread_id}/draft/connect")
    @server.websocket("/api/threads/{thread_id}/draft/connect")
    async def connect_draft(socket: WebSocket, thread_id: str) -> None:
        if not await authenticate_browser(socket):
            return
        guest = "share_id" in socket.path_params

        async def authorize() -> None:
            await guest_check(socket, thread_id, prompt=True)

        async def edit(participant: str, command: DraftCommand) -> None:
            await app().edit_shared_draft(thread_id, participant, command, edit_options=not guest)

        await draft_socket(
            socket,
            app().shared_draft_editor(thread_id),
            edit,
            include_options=not guest,
            authorize=authorize if guest else None,
        )

    @server.get("/api/browser", response_model=BrowserRuntimeState)
    async def browser_runtime() -> BrowserRuntimeState:
        return await app().browser_runtime()

    @server.post("/api/browser/prepare", response_model=BrowserRuntimeState)
    async def prepare_browser() -> BrowserRuntimeState:
        return await app().prepare_browser()

    @server.post("/api/browser/scan", response_model=BrowserScan)
    async def scan_browser_executables() -> BrowserScan:
        return await app().scan_browser_executables()

    @server.post("/api/browser/check", response_model=BrowserSetup, openapi_extra=_body(BrowserConfiguration))
    async def check_browser_configuration(request: Request) -> BrowserSetup:
        return await app().check_browser_configuration(await _document(request, BrowserConfiguration))

    @server.post("/api/browser/macos/settings", status_code=204)
    async def open_macos_browser_settings() -> Response:
        await app().open_macos_browser_settings()
        return Response(status_code=204)

    @server.get("/api/threads/{thread_id}/browser", response_model=BrowserState)
    async def browser_state(thread_id: str) -> BrowserState:
        return await app().browser_state(thread_id)

    @server.post("/api/threads/{thread_id}/browser/start", response_model=BrowserState)
    async def start_browser(thread_id: str) -> BrowserState:
        return await app().start_browser(thread_id)

    @server.post(
        "/api/threads/{thread_id}/browser/reset", response_model=BrowserState, openapi_extra=_body(BrowserCommand)
    )
    async def reset_browser(thread_id: str, request: Request) -> BrowserState:
        return await app().reset_browser(thread_id, await _document(request, BrowserCommand))

    @server.post(
        "/api/threads/{thread_id}/browser/geometry",
        response_model=BrowserGeometryChange,
        openapi_extra=_body(BrowserGeometryRequest),
    )
    async def change_browser_geometry(thread_id: str, request: Request) -> BrowserGeometryChange:
        return await app().change_browser_geometry(thread_id, await _document(request, BrowserGeometryRequest))

    @server.post(
        "/api/threads/{thread_id}/browser/close", response_model=BrowserState, openapi_extra=_body(BrowserCommand)
    )
    async def close_browser_pages(thread_id: str, request: Request) -> BrowserState:
        return await app().close_browser_pages(thread_id, await _document(request, BrowserCommand))

    @server.post(
        "/api/threads/{thread_id}/browser/take-control",
        response_model=BrowserControl,
        openapi_extra=_body(BrowserCommand),
    )
    async def take_browser_control(thread_id: str, request: Request) -> BrowserControl:
        return await app().control_browser(thread_id, await _document(request, BrowserCommand), human=True)

    @server.post(
        "/api/threads/{thread_id}/browser/handback",
        response_model=BrowserControl,
        openapi_extra=_body(BrowserHandbackRequest),
    )
    async def handback_browser(thread_id: str, request: Request) -> BrowserControl:
        return await app().control_browser(thread_id, await _document(request, BrowserHandbackRequest), human=False)

    @server.post(
        "/api/threads/{thread_id}/browser/renew-control",
        response_model=BrowserState,
        openapi_extra=_body(BrowserAccessRequest),
    )
    async def renew_browser_control(thread_id: str, request: Request) -> BrowserState:
        return await app().renew_browser_control(thread_id, await _document(request, BrowserAccessRequest))

    @server.post(
        "/api/threads/{thread_id}/browser/access",
        response_model=BrowserAccess,
        openapi_extra=_body(BrowserAccessRequest),
    )
    async def browser_access(thread_id: str, request: Request) -> BrowserAccess:
        return await app().browser_access(thread_id, await _document(request, BrowserAccessRequest))

    @server.websocket("/api/threads/{thread_id}/browser/connect")
    async def connect_browser(
        socket: WebSocket, thread_id: str, ticket: Annotated[str, Query(min_length=16, max_length=80)]
    ) -> None:
        # HTTP authentication issues a short-lived single-use ticket. The API key never enters the URL.
        try:
            browsers = app().browsers()
            connection = await browsers.connect(thread_id, ticket)
        except (HarnessUiError, OSError, TimeoutError, asyncio.IncompleteReadError):
            await socket.close(code=4403)
            return
        try:
            await socket.accept(subprotocol="binary" if "binary" in socket.scope.get("subprotocols", []) else None)
            if connection.initial_password is not None:
                async with asyncio.timeout(5):
                    await socket.send_json({"password": connection.initial_password})
                    if await socket.receive_text() != "ready":
                        return
            async with create_task_group() as group:

                async def output() -> None:
                    try:
                        while True:
                            data = await connection.read(64 * 1024)
                            if not data:
                                break
                            async with asyncio.timeout(10):
                                await socket.send_bytes(data)
                    finally:
                        group.cancel_scope.cancel()

                async def input_() -> None:
                    try:
                        while True:
                            message = await socket.receive()
                            if not connection.accepts_input:
                                # This transport has no input protocol. Any client
                                # message (including disconnect) ends the viewer.
                                break
                            data = message.get("bytes")
                            if not isinstance(data, bytes) or len(data) > 64 * 1024:
                                break
                            await connection.send(data)
                    finally:
                        group.cancel_scope.cancel()

                async def authority() -> None:
                    try:
                        while True:
                            await asyncio.sleep(1)
                            await browsers.authorize(thread_id)
                            if connection.is_closing():
                                return
                    finally:
                        group.cancel_scope.cancel()

                group.start_soon(output)
                group.start_soon(input_)
                group.start_soon(authority)
        except* (WebSocketDisconnect, OSError, HarnessUiError, TimeoutError):
            pass
        finally:
            await browsers.disconnect(connection)
            try:
                await connection.wait_closed()
            except OSError:
                pass
            try:
                await socket.close()
            except (RuntimeError, WebSocketDisconnect):
                pass

    @server.get("/api/host/terminals", response_model=tuple[TerminalView, ...])
    async def terminals() -> tuple[TerminalView, ...]:
        return await app().list_host_terminals()

    @server.post("/api/host/terminals", response_model=TerminalView, openapi_extra=_body(TerminalCreate))
    async def create_terminal(request: Request) -> TerminalView:
        return await app().create_host_terminal(await _document(request, TerminalCreate))

    @server.get("/api/host/terminals/{terminal_id}", response_model=TerminalView)
    async def terminal(terminal_id: str) -> TerminalView:
        return app().host_terminal(terminal_id).view()

    @server.delete("/api/host/terminals/{terminal_id}", response_model=TerminalView)
    async def close_terminal(terminal_id: str) -> TerminalView:
        return await app().close_host_terminal(terminal_id)

    @server.websocket("/api/host/terminals/{terminal_id}/connect")
    async def connect_terminal(socket: WebSocket, terminal_id: str, cursor: int = 0) -> None:
        if not await authenticate_interactive(socket, api_key):
            return
        delivery = InteractiveOutput(socket)
        try:
            session = app().host_terminal(terminal_id)
        except HarnessUiError as exc:
            await delivery.send(ErrorEnvelope(error=ErrorBody(code=exc.code, message=str(exc))))
            await delivery.close(code=4404)
            return
        participant = session.attach()
        try:
            async with create_task_group() as group:

                async def output() -> None:
                    position = cursor
                    first_frame = True
                    last_epoch = session.control_epoch
                    last_state = session.state
                    last_controller = session.controller
                    last_participants = len(session.participants)
                    while True:
                        if not first_frame and session.state == "running":
                            steps = 5 if session.has_incomplete_frame(position) else 1
                            for _ in range(steps):
                                if (
                                    session.state != last_state
                                    or session.control_epoch != last_epoch
                                    or session.controller != last_controller
                                    or len(session.participants) != last_participants
                                    or session.end - position >= 131072
                                ):
                                    break
                                try:
                                    await asyncio.wait_for(session.changed.wait(), 0.002)
                                except TimeoutError:
                                    if not session.has_incomplete_frame(position):
                                        break
                                else:
                                    if not session.has_incomplete_frame(position) and steps == 1:
                                        break
                        first_frame = False
                        changed = session.changed
                        frame = session.frame(participant, position)
                        await delivery.send(frame)
                        position = frame.end
                        last_epoch = frame.terminal.control_epoch
                        last_state = frame.terminal.state
                        last_controller = frame.terminal.controller
                        last_participants = len(frame.terminal.participants)
                        if frame.terminal.state == "closed":
                            await delivery.close()
                            group.cancel_scope.cancel()
                            return
                        await changed.wait()

                group.start_soon(output)
                try:
                    while True:
                        try:
                            raw = await receive_text(socket, limit=128 * 1024)
                            command = TerminalCommand.model_validate_json(raw)
                            await session.command(participant, command)
                        except (ValidationError, ValueError):
                            await delivery.send(
                                ErrorEnvelope(
                                    error=ErrorBody(code="request_invalid", message="Invalid terminal command.")
                                )
                            )
                        except HarnessUiError as exc:
                            await delivery.send(ErrorEnvelope(error=ErrorBody(code=exc.code, message=str(exc))))
                except WebSocketDisconnect:
                    pass
                finally:
                    group.cancel_scope.cancel()
        except* (WebSocketDisconnect, TimeoutError):
            pass
        finally:
            session.detach(participant)

    @server.post("/api/host/files/pick-directory")
    async def pick_host_directory(request: Request) -> str | None:
        manager = local_file_manager(request)
        if not manager:
            raise HarnessUiError("Local file manager unavailable.", code="host_files_permission_denied")

        return await pick_directory(manager)

    @server.post("/api/host/files/reveal", status_code=204)
    async def reveal_host_file(request: Request, path: NativePath) -> Response:
        app().require_host_files()
        manager = local_file_manager(request)
        if not manager:
            raise HarnessUiError("Local file manager unavailable.", code="host_files_permission_denied")
        entry = await app().host_file_metadata(path)
        if entry.kind not in {"file", "directory"}:
            raise HarnessUiError("Select a regular file or folder.", code="request_invalid")
        await reveal_file(manager, entry.path)
        return Response(status_code=204)

    @server.get("/api/host/files/metadata", response_model=FileEntry)
    async def host_file_metadata(path: NativePath) -> FileEntry:
        return await app().host_file_metadata(path)

    @server.get("/api/host/files", response_model=DirectoryPage)
    async def host_files(
        path: NativePath,
        offset: Annotated[int, Query(ge=0, le=10000)] = 0,
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
        revision: Revision | None = None,
    ) -> DirectoryPage:
        return await app().browse_host_files(path, offset=offset, limit=limit, revision=revision)

    @server.get("/api/host/files/info", response_model=FileInfo)
    async def host_file_info(path: NativePath, expected_revision: Revision | None = None) -> FileInfo:
        return await app().host_file_info(FileReadRequest(path=path, expected_revision=expected_revision))

    @server.get("/api/host/files/text", response_model=FileText)
    async def host_file_text(path: NativePath, expected_revision: Revision | None = None) -> FileText:
        return await app().read_host_file(FileReadRequest(path=path, expected_revision=expected_revision))

    @server.post("/api/host/files/move", response_model=FileEntry, openapi_extra=_body(FileMoveRequest))
    async def move_host_file(request: Request) -> FileEntry:
        app().require_host_files()
        return await app().move_host_file(await _document(request, FileMoveRequest))

    @server.post("/api/host/files/delete", response_model=FileDeletion, openapi_extra=_body(FileDeleteRequest))
    async def delete_host_file(request: Request) -> FileDeletion:
        app().require_host_files()
        return await app().delete_host_file(await _document(request, FileDeleteRequest))

    @server.put(
        "/api/host/files/content",
        response_model=FileEntry,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def upload_host_file(
        request: Request, path: NativePath, expected_revision: Revision | None = None
    ) -> FileEntry:
        app().require_host_files()
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_ATTACHMENT_BYTES:
                raise HarnessUiError("Upload exceeds 10 MiB; no file was written.", code="request_too_large")
            data.extend(chunk)
        return await app().upload_host_file(path, bytes(data), expected_revision=expected_revision)

    @server.post(
        "/api/host/files/transfers", response_model=FileTransferAccess, openapi_extra=_body(FileTransferRequest)
    )
    async def host_file_transfer(request: Request) -> FileTransferAccess:
        selected = await _document(request, FileTransferRequest)
        opened = await app().open_host_file_stream(
            FileReadRequest(path=selected.path, expected_revision=selected.expected_revision)
        )
        try:
            return file_transfers.issue(selected, opened.resolved_path)
        finally:
            await opened.close()

    @server.get(TRANSFER_PATH)
    @server.head(TRANSFER_PATH)
    async def transfer_host_file(request: Request, token: Annotated[str, Query(max_length=32768)]) -> Response:
        selected = file_transfers.verify(token)
        opened = await app().open_host_file_stream(
            FileReadRequest(path=selected.path, expected_revision=selected.expected_revision)
        )
        return await stream_response(
            request,
            opened,
            app().read_host_file_stream,
            filename=Path(selected.path).name,
            media_type=selected.media_type,
            inline=selected.disposition == "inline",
        )

    @server.post(
        "/api/threads/{thread_id}/host-file-captures",
        response_model=FileCapture,
        openapi_extra=_body(FileCaptureRequest),
    )
    async def capture_host_file(thread_id: str, request: Request) -> FileCapture:
        app().require_host_files()
        return await app().capture_host_file(thread_id=thread_id, request=await _document(request, FileCaptureRequest))

    @server.get("/api/threads/{thread_id}/links", response_model=ThreadLinksView)
    async def thread_links(thread_id: str, refresh: Literal["sync", "background"] = "sync") -> ThreadLinksView:
        return await app().thread_links(thread_id, refresh=refresh)

    @server.delete("/api/threads/{thread_id}/links", status_code=204, openapi_extra=_body(UnlinkThreadResource))
    async def unlink_thread_resource(thread_id: str, request: Request) -> Response:
        body = await _document(request, UnlinkThreadResource)
        await app().unlink_thread_resource(thread_id, body.kind, body.target)
        return Response(status_code=204)

    @server.get("/api/host/git/repository", response_model=GitDiscovery)
    async def host_repository(path: NativePath) -> GitDiscovery:
        return await app().discover_host_repository(path)

    @server.get("/api/host/git/status", response_model=GitStatus)
    async def host_git_status(
        path: NativePath,
        include_ignored: bool = False,
        offset: Annotated[int, Query(ge=0, le=10000)] = 0,
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
        expected_revision: Revision | None = None,
        thread_id: Annotated[str | None, Query(max_length=80)] = None,
    ) -> GitStatus:
        return await app().host_git_status(
            path,
            include_ignored=include_ignored,
            offset=offset,
            limit=limit,
            expected_revision=expected_revision,
            thread_id=thread_id,
        )

    @server.get("/api/host/git/diff", response_model=GitDiff)
    async def host_git_diff(
        repository_path: NativePath,
        path: GitPath,
        comparison: Comparison = "unstaged",
        expected_revision: Revision | None = None,
    ) -> GitDiff:
        return await app().read_host_git_diff(
            GitDiffRequest(
                repository_path=repository_path, path=path, comparison=comparison, expected_revision=expected_revision
            )
        )

    @server.post(
        "/api/threads/{thread_id}/host-git-captures",
        response_model=FileCapture,
        openapi_extra=_body(GitCaptureRequest),
    )
    async def capture_host_git_diff(thread_id: str, request: Request) -> FileCapture:
        app().require_host_git()
        return await app().capture_host_git_diff(
            thread_id=thread_id, request=await _document(request, GitCaptureRequest)
        )

    @server.get("/api/setup", response_model=SetupStatus)
    async def setup(rediscover: bool = False) -> SetupStatus:
        return await app().setup_status(rediscover=rediscover)

    @server.post("/api/dictation", response_model=DictationResult, openapi_extra=_body(DictationInput))
    async def dictate(request: Request) -> DictationResult:
        return await app().transcribe(await _document(request, DictationInput, max_bytes=16 * _MAX_BODY))

    @server.post("/api/dictation/chunk", response_model=DictationChunkResult, openapi_extra=_body(DictationChunkInput))
    async def dictate_chunk(request: Request) -> DictationChunkResult:
        document = await _document(request, DictationChunkInput, max_bytes=3 * _MAX_BODY)
        return await while_connected(request, lambda: app().transcribe_dictation_chunk(document))

    @server.post("/api/dictation/finalize", response_model=DictationResult, openapi_extra=_body(DictationFinalizeInput))
    async def finalize_dictation(request: Request) -> DictationResult:
        document = await _document(request, DictationFinalizeInput, max_bytes=8 * _MAX_BODY)
        return await while_connected(request, lambda: app().finalize_dictation(document))

    @server.post("/api/threads/{thread_id}/title-suggestion", response_model=str)
    async def suggest_chat_title(thread_id: str, model_id: str | None = None) -> str:
        return await app().suggest_chat_title(thread_id, model_id=model_id)

    @server.get("/api/models/choices", response_model=ModelChoices)
    async def model_choices() -> ModelChoices:
        return await app().model_choices()

    @server.get("/api/models/catalog", response_model=ModelCatalogSnapshot)
    async def model_catalog() -> ModelCatalogSnapshot:
        return await app().model_catalog()

    @server.post("/api/models/options", response_model=ModelOptions, openapi_extra=_body(ModelOptionsRequest))
    async def model_options(request: Request) -> ModelOptions:
        return await app().model_options(await _document(request, ModelOptionsRequest))

    @server.post("/api/models/prepare", response_model=PreparedModelRecipe, openapi_extra=_body(ModelRecipeRequest))
    async def prepare_model(request: Request) -> PreparedModelRecipe:
        recipe = await app().prepare_model(await _document(request, ModelRecipeRequest))
        return PreparedModelRecipe(
            route=recipe.route,
            base_model=recipe.base_model,
            authentication=recipe.authentication,
            settings=recipe.settings,
            model_configuration=recipe.model_configuration,
            model_characteristics=recipe.model_characteristics,
            pricing=base_model_pricing(recipe.base_model),
        )

    @server.post("/api/setup/preview", response_model=SetupPreview, openapi_extra=_body(SetupSelection))
    async def preview(request: Request) -> SetupPreview:
        return await app().preview_setup(await _document(request, SetupSelection))

    @server.post("/api/setup/apply", response_model=SetupPublication, openapi_extra=_body(SetupApplyRequest))
    async def apply(request: Request) -> SetupPublication:
        document = await _document(request, SetupApplyRequest)
        return await app().apply_setup(document.selection)

    @server.get("/api/computer", response_model=ComputerStatus)
    async def computer_status(request: Request) -> ComputerStatus:
        return await app().computer.status(local_owner=local_computer_owner(request))

    @server.post(
        "/api/computer/quick-model", response_model=ComputerModelChoice, openapi_extra=_body(ComputerQuickModelRequest)
    )
    async def add_computer_model(request: Request) -> ComputerModelChoice:
        return await app().add_computer_model(await _document(request, ComputerQuickModelRequest))

    @server.websocket("/api/computer/ws")
    async def live_computer(socket: WebSocket) -> None:
        await computer_socket(socket, service=app().computer, api_key=api_key, local_owner=local_computer_owner)

    @server.get("/api/envd", response_model=EnvdStatus)
    async def envd_runtime_status(request: Request) -> EnvdStatus:
        status = await app().envd_runtime_status()
        return status.model_copy(update={"macos_settings": sys.platform == "darwin" and local_computer_owner(request)})

    @server.post("/api/envd/macos-settings", status_code=204, openapi_extra=_body(MacosSettingsRequest))
    async def open_envd_macos_settings(request: Request) -> Response:
        if sys.platform != "darwin" or not local_computer_owner(request):
            return _error("macos_settings_unavailable", "Open System Settings on the local Mac.", 403)
        document = await _document(request, MacosSettingsRequest)
        open_settings = (
            browser_macos.open_capture_settings
            if document.pane == "screen_recording"
            else browser_macos.open_accessibility_settings
        )
        try:
            await open_settings()
        except (OSError, TimeoutError):
            return _error("macos_settings_failed", "Could not open System Settings on the local Mac.", 503)
        return Response(status_code=204)

    @server.post("/api/envd/start", response_model=EnvironmentReadiness, openapi_extra=_body(StartEnvdRequest))
    async def start_envd(request: Request) -> EnvironmentReadiness:
        document = await _document(request, StartEnvdRequest)
        return await while_connected(request, lambda: app().start_envd(computer_use=document.computer_use))

    @server.post("/api/envd/restart", response_model=EnvironmentReadiness, openapi_extra=_body(StopEnvdRequest))
    async def restart_envd(request: Request) -> EnvironmentReadiness:
        await _document(request, StopEnvdRequest)
        return await while_connected(request, lambda: app().restart_envd())

    @server.post("/api/envd/reinstall", response_model=EnvironmentReadiness, openapi_extra=_body(StopEnvdRequest))
    async def reinstall_envd(request: Request) -> EnvironmentReadiness:
        await _document(request, StopEnvdRequest)
        return await while_connected(request, lambda: app().restart_envd(reinstall=True))

    @server.post("/api/envd/stop", status_code=204, openapi_extra=_body(StopEnvdRequest))
    async def stop_envd(request: Request) -> Response:
        await _document(request, StopEnvdRequest)
        await app().stop_envd()
        return Response(status_code=204)

    @server.post(
        "/api/environments/preflight", response_model=EnvironmentReadiness, openapi_extra=_body(PreflightRequest)
    )
    async def preflight(request: Request) -> EnvironmentReadiness:
        document = await _document(request, PreflightRequest)
        return await while_connected(
            request, lambda: app().preflight_environment(document.profile_id, project_path=document.project_path)
        )

    async def while_connected[T](request: Request, operation: Callable[[], Awaitable[T]]) -> T:
        result: list[T] = []
        failure: HarnessUiError | None = None
        async with create_task_group() as tasks:

            async def disconnected() -> None:
                while True:
                    incoming = await request.receive()
                    if incoming["type"] == "http.disconnect":
                        tasks.cancel_scope.cancel()
                        return

            tasks.start_soon(disconnected)
            try:
                result.append(await operation())
            except HarnessUiError as error:
                failure = error
            finally:
                tasks.cancel_scope.cancel()
        if failure is not None:
            raise failure
        if not result:
            raise HarnessUiError("The client disconnected.", code="request_disconnected")
        return result[0]

    @server.get("/api/subscriptions/copilot/usage", response_model=CopilotUsage)
    async def copilot_usage() -> CopilotUsage:
        return await app().copilot_usage()

    @server.get("/api/subscriptions", response_model=SubscriptionCatalog)
    async def subscriptions() -> SubscriptionCatalog:
        return await app().subscriptions()

    @server.get("/api/subscriptions/accounts/{account_id}", response_model=AccountProjection)
    async def subscription_account(account_id: str) -> AccountProjection:
        return await app().inspect_subscription_account(account_id)

    @server.post(
        "/api/subscriptions/accounts",
        response_model=SubscriptionAccount,
        openapi_extra=_body(SubscriptionAccountCreate),
    )
    async def create_subscription_account(request: Request) -> SubscriptionAccount:
        return await app().create_subscription_account(await _document(request, SubscriptionAccountCreate))

    @server.patch(
        "/api/subscriptions/accounts/{account_id}",
        response_model=SubscriptionAccount,
        openapi_extra=_body(SubscriptionAccountUpdate),
    )
    async def update_subscription_account(account_id: str, request: Request) -> SubscriptionAccount:
        return await app().update_subscription_account(account_id, await _document(request, SubscriptionAccountUpdate))

    @server.delete("/api/subscriptions/accounts/{account_id}")
    async def delete_subscription_account(account_id: str) -> None:
        await app().delete_subscription_account(account_id)

    @server.post("/api/subscriptions/accounts/{account_id}/logout", response_model=bool)
    async def logout_subscription_account(account_id: str) -> bool:
        return await app().logout_subscription_account(account_id)

    @server.post("/api/subscriptions/accounts/{account_id}/refresh", response_model=UsageSnapshot)
    async def refresh_subscription_usage(account_id: str) -> UsageSnapshot:
        return await app().refresh_subscription_usage(account_id)

    @server.get("/api/subscriptions/accounts/{account_id}/reset-vouchers", response_model=CodexUsage)
    async def subscription_reset_vouchers(account_id: str) -> CodexUsage:
        return await app().codex_usage(account_id)

    @server.post(
        "/api/subscriptions/accounts/{account_id}/reset", response_model=ResetResult, openapi_extra=_body(ResetRequest)
    )
    async def redeem_subscription_reset(account_id: str, request: Request) -> ResetResult:
        return await app().redeem_codex_reset(await _document(request, ResetRequest), account_id)

    @server.get("/api/auth/accounts/{provider}", response_model=AccountProjection)
    async def account(provider: str) -> AccountProjection:
        return await app().inspect_model_account(provider)

    @server.get("/api/auth/accounts/{provider}/sources", response_model=tuple[AccountCandidate, ...])
    async def account_sources(provider: str) -> tuple[AccountCandidate, ...]:
        return await app().model_account_candidates(provider)

    @server.put(
        "/api/auth/accounts/{provider}/selection",
        response_model=AccountProjection,
        openapi_extra=_body(AccountSelection),
    )
    async def select_account(provider: str, request: Request) -> AccountProjection:
        return await app().select_model_account(provider, await _document(request, AccountSelection))

    @server.post("/api/auth/accounts/{provider}/models", response_model=tuple[ModelChoice, ...])
    async def discover_account_models(provider: str, account_id: str | None = None) -> tuple[ModelChoice, ...]:
        return await app().discover_account_models(provider, account_id)

    @server.delete("/api/auth/accounts/{provider}", response_model=bool)
    async def logout_account(provider: str) -> bool:
        return await app().logout_model_account(provider)

    @server.get("/api/catalog", response_model=tuple[CatalogReference, ...])
    async def implementation_catalog() -> tuple[CatalogReference, ...]:
        return await app().list_catalog()

    @server.get("/api/agents/{agent_id}/tool-search", response_model=AgentToolSearchView)
    async def agent_tool_search(agent_id: str) -> AgentToolSearchView:
        return await app().inspect_agent_tool_search(agent_id)

    @server.get("/api/auth/google-ai-plan/client", response_model=GoogleAIPlanClientStatus)
    async def google_ai_plan_client() -> GoogleAIPlanClientStatus:
        return await app().google_ai_plan_client_status()

    @server.put(
        "/api/auth/google-ai-plan/client",
        response_model=GoogleAIPlanClientStatus,
        openapi_extra=_body(GoogleAIPlanClient),
    )
    async def put_google_ai_plan_client(request: Request) -> GoogleAIPlanClientStatus:
        return await app().update_google_ai_plan_client(await _document(request, GoogleAIPlanClient))

    @server.delete("/api/auth/google-ai-plan/client", response_model=GoogleAIPlanClientStatus)
    async def delete_google_ai_plan_client() -> GoogleAIPlanClientStatus:
        return await app().update_google_ai_plan_client(None)

    @server.get("/api/auth/google-ai-plan/inference", response_model=GoogleAIPlanInferenceStatus)
    async def google_ai_plan_inference() -> GoogleAIPlanInferenceStatus:
        return await app().google_ai_plan_inference_status()

    @server.put(
        "/api/auth/google-ai-plan/inference",
        response_model=GoogleAIPlanInferenceStatus,
        openapi_extra=_body(GoogleAIPlanInferenceUpdate),
    )
    async def put_google_ai_plan_inference(request: Request) -> GoogleAIPlanInferenceStatus:
        changes = await _document(request, GoogleAIPlanInferenceUpdate)
        try:
            return await app().update_google_ai_plan_inference(changes)
        except ValidationError:
            raise HarnessUiError(
                "A maximum of 32 custom request headers can be saved.", code="request_invalid"
            ) from None

    @server.delete("/api/auth/google-ai-plan/inference", response_model=GoogleAIPlanInferenceStatus)
    async def delete_google_ai_plan_inference() -> GoogleAIPlanInferenceStatus:
        return await app().update_google_ai_plan_inference(None)

    @server.get("/api/auth/keys", response_model=tuple[ApiKeyStatus, ...])
    async def api_keys() -> tuple[ApiKeyStatus, ...]:
        return await app().list_api_keys()

    @server.put("/api/auth/keys", response_model=ApiKeyStatus, openapi_extra=_body(ApiKeyInput))
    async def put_api_key(request: Request) -> ApiKeyStatus:
        return await app().put_api_key(await _document(request, ApiKeyInput))

    @server.delete("/api/auth/keys/{reference}")
    async def delete_api_key(reference: str) -> None:
        await app().delete_api_key(reference)

    @server.get("/api/auth/logins", response_model=LoginStatus | None)
    async def active_login() -> LoginStatus | None:
        return await app().active_login()

    @server.post("/api/auth/logins", response_model=LoginStatus, openapi_extra=_body(LoginRequest))
    async def start_login(request: Request) -> LoginStatus:
        return await app().start_login(await _document(request, LoginRequest))

    @server.get("/api/auth/logins/{session_id}", response_model=LoginStatus)
    async def login_status(session_id: str) -> LoginStatus:
        return await app().login_status(session_id)

    @server.post(
        "/api/auth/logins/{session_id}/callback", response_model=LoginStatus, openapi_extra=_body(LoginCallbackInput)
    )
    async def submit_login_callback(session_id: str, request: Request) -> LoginStatus:
        value = await _document(request, LoginCallbackInput)
        return await app().submit_login_callback(session_id, value.callback_url.get_secret_value())

    @server.delete("/api/auth/logins/{session_id}", response_model=LoginStatus)
    async def cancel_login(session_id: str) -> LoginStatus:
        return await app().cancel_login(session_id)

    def mcp_logins():
        logins = app().mcp_logins
        if logins is None:
            raise HarnessUiError("MCP login is unavailable.", code="mcp_oauth_unavailable")
        return logins

    @server.get(CALLBACK_PATH, include_in_schema=False)
    async def mcp_oauth_callback(request: Request) -> Response:
        query = dict(request.query_params)
        # Authorization codes and state must not enter the HTTP access log.
        request.scope["query_string"] = b""
        state = query.get("state", "")
        logins = mcp_logins()
        name = logins.cookie_name(state)
        logins.receive(
            state=state,
            cookie=request.cookies.get(name),
            origin=f"{request.url.scheme}://{request.url.netloc}",
            code=query.get("code", ""),
            issuer=query.get("iss"),
            error=query.get("error"),
        )
        response = Response(
            "Authorization received. Return to Harness UI to finish connecting.",
            media_type="text/plain",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
        response.delete_cookie(name, path=CALLBACK_PATH)
        return response

    @server.get("/api/mcp-authorization/status/{kind}/{target_id}", response_model=AuthorizationStatus)
    async def mcp_oauth_status(kind: Literal["mcp", "connector"], target_id: str) -> AuthorizationStatus:
        target = AuthorizationTarget.model_validate({"kind": kind, "id": target_id})
        return await app().mcp_authorization_status(target)

    @server.post(
        "/api/mcp-authorization/start", response_model=OAuthLoginStatus, openapi_extra=_body(AuthorizationTarget)
    )
    async def mcp_oauth_start(request: Request) -> Response:
        target = await _document(request, AuthorizationTarget)
        source = await app().current_configuration()
        oauth_origins = frozenset(source.document.webui.allowed_origins) if source is not None else frozenset()
        incoming = f"{request.url.scheme}://{request.url.netloc}"
        parsed = urlsplit(incoming)
        listener = request.scope.get("server")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"} and listener is not None and port == listener[1]
        if not local and not (parsed.scheme == "https" and incoming in oauth_origins):
            raise HarnessUiError(
                "MCP OAuth requires the loopback listener or an explicit HTTPS webui.allowed_origins entry.",
                code="mcp_oauth_origin_required",
            )
        status, cookie = await app().start_mcp_authorization(target, incoming)
        response = JSONResponse(status.model_dump(mode="json"), headers={"Cache-Control": "no-store"})
        response.set_cookie(
            f"mcpa_{status.attempt_id}",
            cookie,
            max_age=600,
            httponly=True,
            secure=parsed.scheme == "https",
            samesite="lax",
            path=CALLBACK_PATH,
        )
        return response

    @server.get("/api/mcp-authorization/attempts/{attempt_id}", response_model=OAuthLoginStatus)
    async def mcp_oauth_login_status(attempt_id: str) -> OAuthLoginStatus:
        return mcp_logins().status(attempt_id)

    @server.delete("/api/mcp-authorization/attempts/{attempt_id}")
    async def mcp_oauth_cancel(attempt_id: str) -> Response:
        await mcp_logins().cancel(attempt_id)
        return Response(status_code=204)

    @server.post("/api/mcp-authorization/disconnect", openapi_extra=_body(AuthorizationTarget))
    async def mcp_oauth_disconnect(request: Request) -> Response:
        await app().disconnect_mcp_authorization(await _document(request, AuthorizationTarget))
        return Response(status_code=204)

    @server.get("/api/mcp/{server_id}/connection", response_model=McpConnection)
    async def mcp_connection(server_id: str) -> McpConnection:
        return await app().mcp_connection(server_id)

    @server.put(
        "/api/mcp/{server_id}/connection",
        response_model=ConfigurationPublication,
        openapi_extra=_body(McpConnectionUpdate),
    )
    async def update_mcp_connection(server_id: str, request: Request) -> ConfigurationPublication:
        return ConfigurationPublication.from_result(
            await app().update_mcp_server(server_id, await _document(request, McpConnectionUpdate))
        )

    @server.get("/api/mcp/{server_id}/tools", response_model=McpToolSettings)
    async def mcp_tools_settings(server_id: str) -> McpToolSettings:
        return await app().mcp_tool_settings(server_id)

    @server.post("/api/mcp/{server_id}/tools/discover", response_model=tuple[McpToolDescriptor, ...])
    async def mcp_tools_discover(server_id: str) -> tuple[McpToolDescriptor, ...]:
        return await app().discover_mcp_tools(server_id)

    @server.put(
        "/api/mcp/{server_id}/tools", response_model=ConfigurationPublication, openapi_extra=_body(McpToolSelection)
    )
    async def mcp_tools_select(server_id: str, request: Request) -> ConfigurationPublication:
        return ConfigurationPublication.from_result(
            await app().update_mcp_server(server_id, await _document(request, McpToolSelection))
        )

    @server.get("/api/web-providers", response_model=WebProviderCatalogView)
    async def web_providers() -> WebProviderCatalogView:
        return await app().web_provider_catalog()

    @server.get("/api/acp-agents/presets", response_model=tuple[AcpPresetView, ...])
    async def acp_agent_presets() -> tuple[AcpPresetView, ...]:
        return acp_presets()

    @server.post("/api/acp-agents/preset-auth", response_model=AcpAuthStatus, openapi_extra=_body(AcpPresetAuthRequest))
    async def acp_preset_auth(request: Request) -> AcpAuthStatus:
        document = await _document(request, AcpPresetAuthRequest)
        return await while_connected(request, lambda: app().acp_preset_auth(document))

    @server.get("/api/acp-agents/preset-auth/inputs", response_model=tuple[McpInputRequestView, ...])
    async def acp_preset_auth_inputs() -> tuple[McpInputRequestView, ...]:
        return await app().acp_preset_auth_inputs()

    @server.post(
        "/api/acp-agents/preset-auth/inputs/{request_id}/response",
        response_model=McpInputRequestView,
        openapi_extra=_body(McpInputResponse),
    )
    async def respond_acp_preset_auth_input(request_id: str, request: Request) -> McpInputRequestView:
        return await app().respond_acp_preset_auth_input(request_id, await _document(request, McpInputResponse))

    @server.get("/api/acp-agents/{agent_id}/options", response_model=AcpOptionsPreview)
    async def acp_agent_options(
        agent_id: str, request: Request, project_id: str | None = None, coordinator_thread_id: str | None = None
    ) -> AcpOptionsPreview:
        return await while_connected(
            request, lambda: app().acp_agent_options(agent_id, project_id, coordinator_thread_id=coordinator_thread_id)
        )

    @server.post(
        "/api/acp-agents/{agent_id}/options",
        response_model=AcpOptionsPreview,
        openapi_extra=_body(AcpOptionPreviewChange),
    )
    async def preview_acp_agent_options(
        agent_id: str, request: Request, project_id: str | None = None, coordinator_thread_id: str | None = None
    ) -> AcpOptionsPreview:
        document = await _document(request, AcpOptionPreviewChange)
        return await while_connected(
            request,
            lambda: app().acp_agent_options(
                agent_id, project_id, document, coordinator_thread_id=coordinator_thread_id
            ),
        )

    @server.post("/api/acp-agents/{agent_id}/auth", response_model=AcpAuthStatus, openapi_extra=_body(AcpAuthRequest))
    async def acp_auth(agent_id: str, request: Request) -> AcpAuthStatus:
        document = await _document(request, AcpAuthRequest)
        return await while_connected(request, lambda: app().acp_auth(agent_id, document))

    @server.get("/api/acp-agents/{agent_id}/usage", response_model=AcpAgentUsage)
    async def acp_agent_usage(agent_id: str, request: Request) -> AcpAgentUsage:
        return await while_connected(request, lambda: app().acp_agent_usage(agent_id))

    @server.post("/api/acp-agents/{agent_id}/usage/refresh", response_model=AcpAgentUsage)
    async def refresh_acp_agent_usage(agent_id: str, request: Request) -> AcpAgentUsage:
        return await while_connected(request, lambda: app().acp_agent_usage(agent_id, force=True))

    @server.get("/api/acp-agents/{agent_id}/auth/inputs", response_model=tuple[McpInputRequestView, ...])
    async def acp_auth_inputs(agent_id: str) -> tuple[McpInputRequestView, ...]:
        return await app().acp_auth_inputs(agent_id)

    @server.post(
        "/api/acp-agents/{agent_id}/auth/inputs/{request_id}/response",
        response_model=McpInputRequestView,
        openapi_extra=_body(McpInputResponse),
    )
    async def respond_acp_auth_input(agent_id: str, request_id: str, request: Request) -> McpInputRequestView:
        return await app().respond_acp_auth_input(agent_id, request_id, await _document(request, McpInputResponse))

    @server.get("/api/configuration/sources", response_model=ConfigurationSourceCatalog)
    async def configuration_sources() -> ConfigurationSourceCatalog:
        return await app().configuration_sources()

    @server.get("/api/configuration/sources/{relative_path:path}", response_model=ConfigurationSourceView)
    async def configuration_source(relative_path: str) -> ConfigurationSourceView:
        return await app().configuration_source(relative_path=relative_path)

    @server.post(
        "/api/configuration/validate",
        response_model=ConfigurationValidation,
        openapi_extra=_body(ResourceMutationRequest),
    )
    async def validate_source(
        request: Request, path: Annotated[str, Query(min_length=1, max_length=4096)]
    ) -> ConfigurationValidation:
        return await app().validate_configuration(
            relative_path=path, request=await _document(request, ResourceMutationRequest)
        )

    @server.put(
        "/api/configuration/sources/{relative_path:path}",
        response_model=ConfigurationPublication,
        openapi_extra=_body(ResourceMutationRequest),
    )
    async def put_source(relative_path: str, request: Request) -> ConfigurationPublication:
        result = await app().mutate_configuration(
            relative_path=relative_path, request=await _document(request, ResourceMutationRequest)
        )
        return ConfigurationPublication.from_result(result)

    @server.delete("/api/configuration/sources/{relative_path:path}", response_model=ConfigurationPublication)
    async def delete_source(relative_path: str) -> ConfigurationPublication:
        return ConfigurationPublication.from_result(await app().delete_configuration(relative_path=relative_path))

    @server.post(
        "/api/threads/configuration-preview",
        response_model=ThreadConfigurationResolution,
        openapi_extra=_body(NewThreadDefaults),
    )
    async def explain_creation(
        request: Request, coordinator_thread_id: str | None = None
    ) -> ThreadConfigurationResolution:
        return await app().explain_thread_configuration(
            defaults=await _document(request, NewThreadDefaults), coordinator_thread_id=coordinator_thread_id
        )

    @server.post("/api/threads/skills-preview", response_model=SkillCatalogView, openapi_extra=_body(NewThreadDefaults))
    async def preview_skills(
        request: Request, coordinator: bool = False, coordinator_thread_id: str | None = None
    ) -> SkillCatalogView:
        return await app().skill_catalog(
            defaults=await _document(request, NewThreadDefaults),
            coordinator=coordinator,
            coordinator_thread_id=coordinator_thread_id,
        )

    @server.get("/api/threads/{thread_id}/skills", response_model=SkillCatalogView)
    async def thread_skills(thread_id: str, coordinator: bool = False) -> SkillCatalogView:
        return await app().skill_catalog(thread_id=thread_id, coordinator=coordinator)

    @server.post(
        "/api/threads/{thread_id}/skills",
        response_model=SkillCatalogView,
        openapi_extra=_body(EnvironmentSelectionPatch),
    )
    async def preview_thread_skills(thread_id: str, request: Request, coordinator: bool = False) -> SkillCatalogView:
        return await app().skill_catalog(
            thread_id=thread_id,
            environment=await _document(request, EnvironmentSelectionPatch),
            coordinator=coordinator,
        )

    @server.get("/api/threads/{thread_id}/acp-commands", response_model=tuple[AcpCommand, ...])
    async def acp_commands(thread_id: str) -> tuple[AcpCommand, ...]:
        return await app().acp_commands(thread_id)

    @server.get("/api/threads/{thread_id}/acp-options", response_model=tuple[AcpOption, ...])
    async def acp_options(thread_id: str) -> tuple[AcpOption, ...]:
        return await app().acp_options(thread_id)

    @server.put(
        "/api/threads/{thread_id}/acp-options",
        response_model=tuple[AcpOption, ...],
        openapi_extra=_body(AcpOptionChange),
    )
    async def set_acp_option(thread_id: str, request: Request) -> tuple[AcpOption, ...]:
        return await app().acp_options(thread_id, await _document(request, AcpOptionChange))

    @server.get("/api/threads/{thread_id}/configuration", response_model=ThreadConfigurationInspection)
    async def inspect_configuration(thread_id: str) -> ThreadConfigurationInspection:
        return await app().inspect_thread_configuration(thread_id)

    @server.post(
        "/api/threads/{thread_id}/saved-output", response_model=SavedOutputView, openapi_extra=_body(SavedOutputTarget)
    )
    async def saved_output(
        thread_id: str,
        request: Request,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=65536)] = 65536,
    ) -> SavedOutputView:
        return await app().read_saved_output(
            thread_id, await _document(request, SavedOutputTarget), offset=offset, limit=limit
        )

    @server.get("/api/threads/{thread_id}/children/{execution_id}/saved-output", response_model=SavedChildOutputPage)
    async def saved_child_output(
        thread_id: str,
        execution_id: str,
        cursor: Annotated[str | None, Query(max_length=4096)] = None,
        limit: Annotated[int, Query(ge=1, le=20)] = 20,
    ) -> SavedChildOutputPage:
        return await app().saved_child_outputs(thread_id, execution_id, cursor=cursor, limit=limit)

    @server.post(
        "/api/threads/{thread_id}/clear-context", response_model=ThreadDetail, openapi_extra=_body(ThreadContextClear)
    )
    async def clear_context(thread_id: str, request: Request) -> ThreadDetail:
        command = await _document(request, ThreadContextClear)
        return await app().clear_thread_context(
            thread_id=thread_id, expected_continuation_id=command.expected_continuation_id
        )

    @server.patch("/api/threads/{thread_id}/goal", response_model=ThreadDetail, openapi_extra=_body(ThreadGoalEdit))
    async def edit_goal(thread_id: str, request: Request) -> ThreadDetail:
        command = await _document(request, ThreadGoalEdit)
        return await app().edit_thread_goal(
            thread_id=thread_id,
            objective=command.objective,
            expected_revision=command.expected_revision,
            expected_goal_id=command.expected_goal_id,
            expected_continuation_id=command.expected_continuation_id,
            notify=command.notify,
        )

    @server.post(
        "/api/threads/{thread_id}/cancel-goal", response_model=ThreadDetail, openapi_extra=_body(ThreadGoalCancel)
    )
    async def cancel_goal(thread_id: str, request: Request) -> ThreadDetail:
        command = await _document(request, ThreadGoalCancel)
        return await app().cancel_thread_goal(
            thread_id=thread_id, expected_continuation_id=command.expected_continuation_id
        )

    @server.get("/api/threads/{thread_id}/context-usage", response_model=ContextUsageView)
    async def context_usage(thread_id: str) -> ContextUsageView:
        return await app().context_usage(thread_id)

    @server.get("/api/usage", response_model=UsageAnalyticsView)
    async def usage_analytics(query: Annotated[UsageQuery, Query()]) -> UsageAnalyticsView:
        return await app().usage_analytics(query)

    @server.get("/api/threads/{thread_id}/usage", response_model=ThreadUsageView)
    async def usage(thread_id: str) -> ThreadUsageView:
        return await app().thread_usage(thread_id=thread_id)

    @server.patch(
        "/api/threads/{thread_id}/configuration",
        response_model=ThreadSummary,
        openapi_extra=_body(ThreadConfigurationMutationInput),
    )
    async def patch_configuration(thread_id: str, request: Request) -> ThreadSummary:
        return await app().patch_thread_configuration(
            thread_id=thread_id, mutation=await _document(request, ThreadConfigurationMutationInput)
        )

    @server.get(
        "/api/threads/{thread_id}/project-defaults",
        response_model=ProjectDefaultsPreview,
        response_model_exclude_unset=True,
    )
    async def project_defaults(thread_id: str) -> ProjectDefaultsPreview:
        return await app().preview_project_defaults(thread_id=thread_id)

    @server.post(
        "/api/threads/{thread_id}/project-defaults",
        response_model=ThreadSummary,
        openapi_extra=_body(ProjectDefaultsApply),
    )
    async def apply_project_defaults(thread_id: str, request: Request) -> ThreadSummary:
        return await app().apply_project_defaults(
            thread_id=thread_id, request=await _document(request, ProjectDefaultsApply)
        )

    @server.get(
        "/api/threads/{thread_id}/project-environments",
        response_model=ProjectDefaultsPreview,
        response_model_exclude_unset=True,
    )
    async def project_environments(thread_id: str) -> ProjectDefaultsPreview:
        return await app().preview_project_defaults(thread_id=thread_id, environments_only=True)

    @server.post(
        "/api/threads/{thread_id}/project-environments",
        response_model=ThreadSummary,
        openapi_extra=_body(ProjectDefaultsApply),
    )
    async def apply_project_environments(thread_id: str, request: Request) -> ThreadSummary:
        return await app().apply_project_defaults(
            thread_id=thread_id, request=await _document(request, ProjectDefaultsApply), environments_only=True
        )

    @server.get("/api/projects", response_model=tuple[ProjectSummary, ...])
    async def projects() -> tuple[ProjectSummary, ...]:
        return await app().projects()

    @server.patch("/api/threads/{thread_id}/coordinator", response_model=ThreadSummary)
    async def set_auto_followup(thread_id: str, body: CoordinatorUpdate) -> ThreadSummary:
        return await app().set_auto_followup(thread_id, body.auto_followup)

    @server.get("/api/threads/{thread_id}/branch-points")
    async def branch_points(thread_id: str) -> BranchPoints:
        return await app().branch_points(thread_id)

    @server.post("/api/threads/{thread_id}/branch", response_model=ThreadSummary, openapi_extra=_body(BranchRequest))
    async def branch_thread(thread_id: str, request: Request) -> ThreadSummary:
        return await app().branch_thread(thread_id, await _document(request, BranchRequest))

    @server.post(
        "/api/threads/{thread_id}/edit-message",
        response_model=MessageEditReceipt,
        openapi_extra=_body(MessageEditRequest),
        dependencies=[Depends(browser_submission)],
    )
    async def edit_message(thread_id: str, request: Request) -> MessageEditReceipt:
        document = await _document(request, MessageEditRequest)
        try:
            return await app().edit_thread_message(
                thread_id=thread_id,
                selection=document.selection,
                prompt=document.input(),
                skill_references=document.skill_references,
            )
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="input_invalid") from exc

    @server.post("/api/threads/{thread_id}/side", response_model=SideFrame, openapi_extra=_body(SideQuestion))
    async def open_side(thread_id: str, request: Request) -> SideFrame:
        document = await _document(request, SideQuestion) if await request.body() else SideQuestion()
        return await app().open_side(thread_id, document.question, fresh=document.fresh)

    @server.post(
        "/api/threads/{thread_id}/side/{side_id}/turns", response_model=SideFrame, openapi_extra=_body(SideTurn)
    )
    async def send_side(thread_id: str, side_id: str, request: Request) -> SideFrame:
        document = await _document(request, SideTurn)
        return await app().send_side(thread_id, side_id, document.question)

    @server.post(
        "/api/threads/{thread_id}/side/{side_id}/cancel", response_model=SideFrame, openapi_extra=_body(SideCancel)
    )
    async def cancel_side(thread_id: str, side_id: str, request: Request) -> SideFrame:
        document = await _document(request, SideCancel)
        return await app().cancel_side(thread_id, side_id, document.turn_id)

    @server.delete("/api/threads/{thread_id}/side/{side_id}", status_code=204)
    async def close_side(thread_id: str, side_id: str) -> None:
        await app().close_side(thread_id, side_id)

    @server.post("/api/threads/{thread_id}/fork", response_model=ThreadSummary)
    async def fork_thread(thread_id: str) -> ThreadSummary:
        return await app().fork_thread(thread_id)

    @server.post("/api/threads/{thread_id}/coordinator", response_model=ThreadSummary)
    async def promote_coordinator(thread_id: str) -> ThreadSummary:
        return await app().promote_coordinator(thread_id)

    @server.get("/api/threads/{thread_id}/decisions", response_model=DecisionBatchView | None)
    async def decision_batch(
        thread_id: str, expected_continuation_id: Annotated[str | None, Query(max_length=80)] = None
    ) -> DecisionBatchView | None:
        return await app().thread_decisions(thread_id=thread_id, expected_continuation_id=expected_continuation_id)

    @server.post(
        "/api/threads/{thread_id}/decisions/extend",
        response_model=DecisionDeadlineView,
        openapi_extra=_body(DecisionExtension),
    )
    async def extend_decisions(thread_id: str, request: Request) -> DecisionDeadlineView:
        document = await _document(request, DecisionExtension)
        return await app().extend_decisions(thread_id, document.continuation_id)

    @server.get("/api/host-activity", response_model=HostActivitySnapshot)
    async def host_activity() -> HostActivitySnapshot:
        return await app().host_activity()

    @server.get("/api/selectors", response_model=ThreadSelectorCatalog)
    async def selectors() -> ThreadSelectorCatalog:
        return await app().thread_selectors()

    @server.post("/api/threads/lookup", response_model=ThreadPage, openapi_extra=_body(ThreadLookup))
    async def lookup_threads(request: Request) -> ThreadPage:
        query = await _document(request, ThreadLookup)
        return await app().lookup_threads(thread_ids=query.thread_ids, memory=query.memory)

    @server.post(
        "/api/threads/activity/lookup", response_model=tuple[ThreadActivityView, ...], openapi_extra=_body(ThreadLookup)
    )
    async def lookup_thread_activity(request: Request) -> tuple[ThreadActivityView, ...]:
        query = await _document(request, ThreadLookup)
        return await app().lookup_thread_activity(thread_ids=query.thread_ids)

    @server.get("/api/threads/activity", response_model=ThreadActivityPage)
    async def thread_activity(
        project_id: Annotated[str | None, Query(max_length=128)] = None,
        project_scope: Literal["all", "projectless", "unavailable"] = "all",
        query: Annotated[str | None, Query(max_length=512)] = None,
        include_archived: bool = False,
        archived_only: bool = False,
        include_active: bool = False,
        include_starred: bool = False,
        include_pending: bool = False,
        pinned: bool | None = None,
        coordinator_thread_id: Annotated[str | None, Query(max_length=80)] = None,
        independent_only: bool = False,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ThreadActivityPage:
        return await app().thread_activity(
            project_id=project_id,
            project_scope=project_scope,
            query=query,
            include_archived=include_archived,
            archived_only=archived_only,
            include_active=include_active,
            include_starred=include_starred,
            include_pending=include_pending,
            pinned=pinned,
            coordinator_thread_id=coordinator_thread_id,
            independent_only=independent_only,
            cursor=cursor,
            limit=limit,
        )

    @server.get("/api/threads/{thread_id}/work", response_model=ThreadWork)
    async def work(
        thread_id: str,
        include: Annotated[tuple[Literal["tasks", "notes"], ...], Query(max_length=2)] = (),
    ) -> ThreadWork:
        return await app().thread_work(thread_id=thread_id, include=tuple(include))

    @server.get("/api/threads/{thread_id}/children", response_model=ChildExecutionPage)
    async def children(
        thread_id: str,
        execution_id: Annotated[str | None, Query(max_length=80)] = None,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        latest: Annotated[
            bool,
            Query(description="List each child conversation's latest execution, running first, then newest first."),
        ] = False,
    ) -> ChildExecutionPage:
        return await app().query_child_executions(
            parent_thread_id=thread_id, execution_id=execution_id, cursor=cursor, limit=limit, latest=latest
        )

    @server.get("/api/threads/{thread_id}/tool-executions", response_model=tuple[ToolExecutionView, ...])
    async def tool_executions(
        thread_id: str,
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=100),
        active: bool | None = None,
        kind: Literal["external"] | None = None,
    ) -> tuple[ToolExecutionView, ...]:
        return await app().tool_executions(thread_id, offset=offset, limit=limit, active=active, kind=kind)

    @server.post(
        "/api/threads/{thread_id}/tool-executions/{execution_id}/respond",
        response_model=ToolExecutionView,
        openapi_extra=_body(ToolExecutionResponse),
    )
    async def respond_tool_execution(thread_id: str, execution_id: str, request: Request) -> ToolExecutionView:
        return await app().respond_tool_execution(
            thread_id, execution_id, await _document(request, ToolExecutionResponse)
        )

    @server.get(
        "/api/threads/{thread_id}/tool-executions/{execution_id}/output", response_model=ToolExecutionOutputView
    )
    async def tool_execution_output(thread_id: str, execution_id: str) -> ToolExecutionOutputView:
        return await app().tool_execution_output(thread_id, execution_id)

    @server.post("/api/threads/{thread_id}/tool-executions/{execution_id}/cancel", response_model=ToolExecutionView)
    async def cancel_tool_execution(thread_id: str, execution_id: str) -> ToolExecutionView:
        return await app().cancel_tool_execution(thread_id, execution_id)

    @server.post("/api/threads/{thread_id}/children/{execution_id}/cancel", response_model=ChildControlResult)
    async def cancel_child(thread_id: str, execution_id: str) -> ChildControlResult:
        return await app().cancel_child_execution(parent_thread_id=thread_id, execution_id=execution_id)

    @server.get("/api/memory/files", response_model=tuple[MemoryFileEntry, ...])
    async def memory_files(project_id: str | None = None) -> tuple[MemoryFileEntry, ...]:
        return await app().memory_files(project_id=project_id)

    @server.get("/api/memory/file", response_model=MemoryFileText)
    async def memory_file(path: str, project_id: str | None = None) -> MemoryFileText:
        return await app().memory_file(path=path, project_id=project_id)

    @server.get("/api/threads", response_model=ThreadPage)
    async def threads(
        memory: bool = False,
        projectless: bool = False,
        query: Annotated[str | None, Query(max_length=500)] = None,
        project_id: str | None = None,
        include_archived: bool = False,
        unread: bool | None = None,
        sort: Literal["updated", "activity", "touched"] = "updated",
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ThreadPage:
        return await app().list_threads(
            memory=memory,
            projectless=projectless,
            query=query,
            project_id=project_id,
            include_archived=include_archived,
            unread=unread,
            sort=sort,
            cursor=cursor,
            limit=limit,
        )

    @server.post("/api/threads/read", response_model=ThreadPage, openapi_extra=_body(ThreadReadAcknowledgement))
    async def acknowledge_threads_read(request: Request) -> ThreadPage:
        return await app().acknowledge_threads_read(await _document(request, ThreadReadAcknowledgement))

    @server.post("/api/threads/{thread_id}/unread", response_model=ThreadSummary)
    async def mark_thread_unread(thread_id: str) -> ThreadSummary:
        return await app().mark_thread_unread(thread_id)

    @server.post("/api/threads", response_model=ThreadSummary, openapi_extra=_body(CreateThreadRequest))
    async def create(request: Request) -> ThreadSummary:
        document = await _document(request, CreateThreadRequest)
        return await app().create_thread(
            defaults=document.defaults,
            acp_options=document.acp_options,
            title=document.title,
            thread_id=document.thread_id,
            coordinator=document.coordinator,
            coordinator_thread_id=document.coordinator_thread_id,
        )

    @server.get("/api/threads/{thread_id}/deletion", response_model=ThreadDeletionPreview)
    async def preview_thread_deletion(thread_id: str) -> ThreadDeletionPreview:
        return await app().preview_thread_deletion(thread_id)

    @server.delete("/api/threads/{thread_id}", response_model=tuple[str, ...])
    async def delete_thread(
        thread_id: str,
        expected_version: Annotated[int, Query(ge=1)],
        delete_workers: bool = False,
        workers_digest: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None,
        stop_active: bool = False,
    ) -> tuple[str, ...]:
        return await app().delete_thread(
            thread_id=thread_id,
            expected_version=expected_version,
            delete_workers=delete_workers,
            workers_digest=workers_digest,
            stop_active=stop_active,
        )

    register_schedule_routes(server, lambda: app().schedules())

    @server.get("/api/threads/{thread_id}", response_model=ThreadDetail)
    async def thread(thread_id: str) -> ThreadDetail:
        return await app().get_thread(thread_id, pending_prompt_scope="owner")

    async def admitted_display(_thread_id: str) -> None:
        # HostAccess admits owners; require_guest authenticates the grant and checks its Thread scope.
        pass

    @server.get("/api/threads/{thread_id}/display", response_model=DisplayWindow)
    async def thread_display(
        request: Request, thread_id: str, query: Annotated[DisplayQuery, Query()]
    ) -> DisplayWindow:
        return await app().get_thread_display(
            DisplayAccess(admitted_display, guest="share_id" in request.path_params), thread_id, query
        )

    @server.get("/api/threads/{thread_id}/display/items/{item_id}/content/{field}", response_model=DisplayValue)
    async def thread_display_content(
        request: Request,
        thread_id: str,
        item_id: str,
        field: str,
        continuation_id: Annotated[str, Query(min_length=1, max_length=80)],
        ordinal: Annotated[int, Query(ge=1)],
        ref_id: Annotated[str, Query(min_length=1, max_length=128)],
    ) -> DisplayValue:
        return await app().get_thread_display_content(
            DisplayAccess(admitted_display, guest="share_id" in request.path_params),
            thread_id,
            continuation_id,
            item_id,
            ordinal,
            field,
            ref_id,
        )

    @server.get("/api/threads/{thread_id}/conversation", response_model=TranscriptPage)
    async def conversation(
        request: Request, thread_id: str, expected_continuation_id: str | None = None
    ) -> TranscriptPage:
        page = await app().get_thread_conversation(
            thread_id=thread_id, expected_continuation_id=expected_continuation_id
        )
        return guest_transcript(page) if "share_id" in request.path_params else page

    @server.get("/api/threads/{thread_id}/transcript", response_model=TranscriptPage)
    async def transcript(
        request: Request,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        turn_id: str | None = None,
        before_position: Annotated[int | None, Query(ge=0)] = None,
    ) -> TranscriptPage:
        page = await app().get_thread_transcript(
            thread_id=thread_id,
            expected_continuation_id=expected_continuation_id,
            cursor=cursor,
            limit=limit,
            turn_id=turn_id,
            before_position=before_position,
        )
        return guest_transcript(page) if "share_id" in request.path_params else page

    @server.get("/api/threads/{thread_id}/display/inputs", response_model=InputPreviewPage)
    async def input_previews(
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
    ) -> InputPreviewPage:
        return await app().get_thread_input_previews(
            thread_id=thread_id,
            expected_continuation_id=expected_continuation_id,
            cursor=cursor,
            limit=limit,
        )

    @server.get("/api/threads/{thread_id}/input-history", response_model=InputHistoryPage)
    async def input_history(
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 12,
    ) -> InputHistoryPage:
        return await app().get_thread_input_history(
            thread_id=thread_id, expected_continuation_id=expected_continuation_id, cursor=cursor, limit=limit
        )

    @server.get("/api/threads/{thread_id}/inputs", response_model=TranscriptInputPage)
    async def transcript_inputs(
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
        navigation_only: bool = False,
    ) -> TranscriptInputPage:
        return await app().get_thread_inputs(
            thread_id=thread_id,
            expected_continuation_id=expected_continuation_id,
            cursor=cursor,
            navigation_only=navigation_only,
            limit=limit,
        )

    @server.patch(
        "/api/threads/{thread_id}/metadata", response_model=ThreadSummary, openapi_extra=_body(ThreadMetadataMutation)
    )
    async def metadata(thread_id: str, request: Request) -> ThreadSummary:
        return await app().update_thread_metadata(
            thread_id=thread_id, mutation=await _document(request, ThreadMetadataMutation)
        )

    @server.post(
        "/api/threads/{thread_id}/attachments",
        response_model=ThreadAttachment,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def upload_attachment(
        thread_id: str, request: Request, name: Annotated[str, Query(min_length=1, max_length=255)]
    ) -> ThreadAttachment:
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_ATTACHMENT_BYTES:
                raise HarnessUiError("Attachment exceeds 10 MiB.", code="request_too_large")
            data.extend(chunk)
        media_type = request.headers.get("content-type", "").split(";", 1)[0]
        try:
            return await app().stage_thread_attachment(
                thread_id=thread_id,
                upload=AttachmentUpload(
                    name, bytes(data), media_type if media_type and media_type != "application/octet-stream" else None
                ),
            )
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="attachment_invalid") from exc

    @server.get("/api/threads/{thread_id}/attachments/{attachment_id}/metadata", response_model=ThreadAttachment)
    async def attachment_metadata(thread_id: str, attachment_id: str) -> ThreadAttachment:
        try:
            attachment, _ = await app().read_thread_attachment(thread_id=thread_id, attachment_id=attachment_id)
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="attachment_invalid") from exc
        return attachment

    @server.get("/api/threads/{thread_id}/attachments/{attachment_id}")
    async def download_attachment(thread_id: str, attachment_id: str) -> Response:
        try:
            attachment, data = await app().read_thread_attachment(thread_id=thread_id, attachment_id=attachment_id)
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="attachment_invalid") from exc
        return Response(
            data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(attachment.name, safe='')}",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @server.post(
        "/api/threads/{thread_id}/submit",
        response_model=RootRunReceipt,
        openapi_extra=_body(SubmitCommand),
        dependencies=[Depends(browser_submission)],
    )
    async def submit(thread_id: str, request: Request) -> RootRunReceipt:
        with submit_timing(thread_id):
            with submit_phase("prepare"):
                # Ordered input and its base64 CRDT capture can each contain the prompt.
                document = (await _document(request, SubmitCommand, max_bytes=2 * _MAX_BODY)).root
            try:
                if isinstance(document, RetryPromptRequest):
                    receipt = await app().retry_pending_prompt(
                        thread_id, retry_of=document.retry_of, source_id=document.source_id
                    )
                else:
                    controls = document.controls().model_dump(exclude_none=True)
                    overrides = (
                        RunModelOverrides(model_id=document.model_id, **controls)
                        if document.model_id or controls
                        else None
                    )
                    receipt = await app().submit_thread(
                        thread_id=thread_id,
                        prompt=document.input(),
                        app_context=document.app_context,
                        mode=document.mode,
                        environment=document.environment,
                        model_overrides=overrides,
                        skill_references=document.skill_references,
                        input_surface="webui",
                        ingress="owner_browser",
                        draft=document.draft,
                    )
            except ValueError as exc:
                raise HarnessUiError(str(exc), code="input_invalid") from exc

            with submit_phase("inbox"):
                await app().inbox().acknowledge_owner_input(thread_id, through=receipt.submitted_at)
            return receipt

    @server.post(
        "/api/threads/{thread_id}/decisions", response_model=RootRunReceipt, openapi_extra=_body(DecisionResponseBatch)
    )
    async def decisions(thread_id: str, request: Request) -> RootRunReceipt:
        receipt = await app().respond_decisions(
            thread_id=thread_id, response=await _document(request, DecisionResponseBatch)
        )
        await app().inbox().acknowledge_owner_input(thread_id, through=receipt.submitted_at)
        return receipt

    @server.get("/api/operations/{receipt_id}", response_model=RootOperationView)
    async def operation(receipt_id: str) -> RootOperationView:
        return await app().get_root_operation(receipt_id)

    @server.post(
        "/api/operations/{receipt_id}/steer", response_model=RootControlResult, openapi_extra=_body(RootSteerRequest)
    )
    async def steer(receipt_id: str, request: Request) -> RootControlResult:
        document = await _document(request, RootSteerRequest, max_bytes=2 * _MAX_BODY)
        try:
            return await app().steer_root_operation(
                receipt_id=receipt_id,
                message=document.input(),
                skill_references=document.skill_references,
                draft=document.draft,
                acknowledge_inbox=True,
            )
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="input_invalid") from exc

    @server.post("/api/operations/{receipt_id}/cancel", response_model=RootControlResult)
    async def cancel(receipt_id: str) -> RootControlResult:
        return await app().cancel_root_operation(receipt_id)

    async def focus_frames(
        thread_id: str, after: str | None, *, guest: bool = False
    ) -> AsyncGenerator[FocusSnapshotFrame | FocusReplayFrame | FocusReadyFrame | FocusEventFrame | ResetFrame]:
        try:
            if after is not None:
                parsed = _parse_cursor(after, "focus", thread_id)
                async with app().live_events(
                    root_thread_id=thread_id, after=LiveCursor(epoch=parsed.epoch, sequence=parsed.sequence)
                ) as subscription:
                    subscription.use_reconnect_recovery()
                    yield FocusReadyFrame(resume_cursor=after)
                    async for event in subscription:
                        yield FocusEventFrame(
                            event=event, resume_cursor=_cursor("focus", thread_id, event.epoch, event.sequence)
                        )
            else:
                async with app().watch_thread(
                    root_thread_id=thread_id, guest=guest, include_pending_prompt=not guest
                ) as watch:
                    watch.events.use_reconnect_recovery()
                    yield FocusSnapshotFrame(
                        snapshot=watch.snapshot,
                        resume_cursor=(
                            _cursor("focus", thread_id, watch.snapshot.epoch, watch.snapshot.cutover_sequence)
                            if watch.root_stream is None
                            else None
                        ),
                    )
                    if watch.root_stream is not None:
                        for batch in watch.root_stream.batches():
                            yield FocusReplayFrame(run_id=watch.root_stream.summary.run_id, events=batch)
                        # Even the final batch can contain a large snapshot row.
                        batch = ()
                        yield FocusReadyFrame(
                            resume_cursor=_cursor(
                                "focus", thread_id, watch.snapshot.epoch, watch.snapshot.cutover_sequence
                            )
                        )
                    events = watch.events
                    del watch
                    async for event in events:
                        yield FocusEventFrame(
                            event=event, resume_cursor=_cursor("focus", thread_id, event.epoch, event.sequence)
                        )
        except HarnessUiError as exc:
            get_logger(__name__).info("Reset focused live channel", extra={"thread_id": thread_id, "reason": exc.code})
            yield ResetFrame(reason=exc.code)

    async def summary_frames(after: str | None) -> AsyncGenerator[SummaryOpenFrame | SummaryEventFrame | ResetFrame]:
        try:
            parsed = None if after is None else _parse_cursor(after, "summary", None)
            cursor = None if parsed is None else SummaryCursor(epoch=parsed.epoch, sequence=parsed.sequence)
            async with app().summary_events(after=cursor) as subscription:
                cutover = subscription.cursor
                yield SummaryOpenFrame(
                    cursor=cutover,
                    resume_cursor=_cursor("summary", None, cutover.epoch, cutover.sequence),
                    resumed=after is not None,
                )
                async for event in subscription:
                    yield SummaryEventFrame(
                        event=event, resume_cursor=_cursor("summary", None, event.epoch, event.sequence)
                    )
        except HarnessUiError as exc:
            get_logger(__name__).info("Reset summary live channel", extra={"reason": exc.code})
            yield ResetFrame(reason=exc.code)

    async def browser_frames(thread_id: str) -> AsyncGenerator[BrowserStateFrame | ResetFrame]:
        try:
            while True:
                changed = app().browsers().geometry_changed
                yield BrowserStateFrame(state=await app().browser_state(thread_id))
                await changed.wait()
        except HarnessUiError as exc:
            yield ResetFrame(reason=exc.code)

    async def side_frames(thread_id: str) -> AsyncGenerator[SideEvent | ResetFrame]:
        try:
            async with aclosing(app().side_events(thread_id)) as events:
                async for event in events:
                    yield event
        except HarnessUiError as exc:
            yield ResetFrame(reason=exc.code)

    @server.websocket("/api/shared/{share_id}/realtime/connect")
    @server.websocket("/api/realtime/connect")
    async def realtime(socket: WebSocket) -> None:
        if not await authenticate_browser(socket):
            return
        channels: dict[str, tuple[CancelScope, str | None, str]] = {}
        output = InteractiveOutput(socket)
        send, close = output.send, output.close

        try:
            async with create_task_group() as group:

                async def observe(command: RealtimeCommand, *, task_status: TaskStatus[None]) -> None:
                    with CancelScope() as scope:
                        channels[command.channel] = (scope, command.root_thread_id, command.stream)
                        task_status.started()
                        share_id = socket.path_params.get("share_id")
                        projection = GuestToolEvents() if isinstance(share_id, str) else None
                        if command.stream == "browser" and command.root_thread_id is not None:
                            frames = browser_frames(command.root_thread_id)
                        elif command.stream == "side" and command.root_thread_id is not None:
                            frames = side_frames(command.root_thread_id)
                        elif command.root_thread_id is not None:
                            frames = focus_frames(command.root_thread_id, command.after, guest=projection is not None)
                        else:
                            frames = summary_frames(command.after)
                        try:
                            async for frame in frames:
                                if (
                                    isinstance(frame, FocusSnapshotFrame)
                                    and isinstance(share_id, str)
                                    and projection is not None
                                ):
                                    thread = await app().sharing.thread(
                                        share_id, frame.snapshot.thread.thread.thread_id, include_display=True
                                    )
                                    operation = frame.snapshot.root_operation
                                    if operation is not None:
                                        operation = operation.model_copy(
                                            update={
                                                "available_actions": tuple(
                                                    a
                                                    for a in operation.available_actions
                                                    if a == "wait"
                                                    or (a == "steer" and "steer" in thread.available_actions)
                                                )
                                            }
                                        )
                                    frame = frame.model_copy(
                                        update={
                                            "snapshot": frame.snapshot.model_copy(
                                                update={
                                                    "thread": thread,
                                                    "root_operation": operation,
                                                    "mcp_inputs": (),
                                                    "tool_executions": tuple(
                                                        item
                                                        for item in frame.snapshot.tool_executions
                                                        if item.external_kind is None
                                                    ),
                                                    "recent_events": tuple(
                                                        projection.event(event.run_id, event)
                                                        for event in frame.snapshot.recent_events
                                                    ),
                                                }
                                            )
                                        }
                                    )
                                    del thread, operation
                                elif projection is not None and isinstance(frame, FocusEventFrame):
                                    frame = frame.model_copy(
                                        update={"event": projection.event(frame.event.run_id, frame.event)}
                                    )
                                await send(RealtimeFrame(channel=command.channel, frame=frame))
                                del frame
                        except HarnessUiError:
                            await close(code=4401, reason="Sharing access changed")
                            group.cancel_scope.cancel()
                        finally:
                            await frames.aclose()
                            current = channels.get(command.channel)
                            if current is not None and current[0] is scope:
                                channels.pop(command.channel, None)

                async def trim_idle_channels() -> set[str]:
                    active = set(await app().active_root_thread_ids())
                    idle = [channel for channel, (_, root, _) in channels.items() if root not in active]
                    # Active capacity follows admitted work, not an arbitrary tab
                    # limit. Completed roots return to the finite idle allowance.
                    expired = [(channel, channels.pop(channel)[0]) for channel in idle[:-12]]
                    for _, scope in expired:
                        scope.cancel()
                    # Detach the entire batch before yielding: heartbeat and
                    # command handling can trim or unsubscribe concurrently.
                    for channel, _ in expired:
                        await send(RealtimeFrame(channel=channel, frame=ResetFrame(reason="channel_limit")))
                    return active

                async def heartbeat() -> None:
                    while not stopping.is_set():
                        await trim_idle_channels()
                        await send(RealtimePing())
                        deadline = current_time() + 20
                        with move_on_after(20):
                            await stopping.wait()
                        lag = current_time() - deadline
                        if lag > 1:
                            get_logger(__name__).warning(
                                "Realtime heartbeat delayed", extra={"lag_ms": round(lag * 1000)}
                            )
                    await close(code=1001)
                    group.cancel_scope.cancel()

                async def check_channels() -> None:
                    await guest_check(socket)
                    for _, root, _ in tuple(channels.values()):
                        await guest_check(socket, root)

                group.start_soon(guard_guest, socket, output, check_channels, group.cancel_scope)
                group.start_soon(heartbeat)
                try:
                    while True:
                        with fail_after(60):
                            raw = await receive_text(socket, limit=4096)
                        command = RealtimeCommand.model_validate_json(raw)
                        if command.kind == "pong":
                            continue
                        previous = channels.pop(command.channel, None)
                        if previous is not None:
                            previous[0].cancel()
                        if command.kind == "subscribe":
                            if "share_id" in socket.path_params:
                                try:
                                    if command.root_thread_id is None or command.stream in {"browser", "side"}:
                                        raise forbidden()
                                    await guest_check(socket, command.root_thread_id)
                                except HarnessUiError as exc:
                                    await send(
                                        RealtimeFrame(channel=command.channel, frame=ResetFrame(reason=exc.code))
                                    )
                                    continue
                            active = await trim_idle_channels()
                            duplicate = any(
                                root == command.root_thread_id and stream == command.stream
                                for _, root, stream in channels.values()
                            )
                            idle_count = sum(root not in active for _, root, _ in channels.values())
                            if duplicate or (command.root_thread_id not in active and idle_count >= 12):
                                await send(
                                    RealtimeFrame(channel=command.channel, frame=ResetFrame(reason="channel_limit"))
                                )
                                continue
                            await group.start(observe, command)
                except (ValidationError, ValueError):
                    await close(code=4400, reason="Invalid realtime command")
                except TimeoutError:
                    await close(code=4408, reason="Realtime heartbeat timed out")
                except WebSocketDisconnect:
                    pass
                finally:
                    group.cancel_scope.cancel()
        except* (WebSocketDisconnect, TimeoutError):
            pass

    async def require_guest(request: Request, share_id: str) -> None:
        authorization = request.headers.get("authorization", "")
        if not authorization.startswith("Bearer ") or len(authorization) > 4096:
            raise unavailable()
        await app().sharing.authenticate(share_id, authorization[7:])
        thread_id = request.path_params.get("thread_id")
        receipt_id = request.path_params.get("receipt_id")
        if isinstance(receipt_id, str):
            try:
                thread_id = (await app().get_root_operation(receipt_id)).receipt.thread_id
            except HarnessUiError:
                raise unavailable() from None
        if isinstance(thread_id, str):
            await app().sharing.thread(share_id, thread_id)

    async def require_prompt(share_id: str) -> None:
        await app().sharing.active(share_id, prompt=True)

    guest = APIRouter(prefix="/api/shared/{share_id}", dependencies=[Depends(require_guest)])

    @guest.get("/access", response_model=ShareAccess)
    async def shared_access(share_id: str, request: Request) -> ShareAccess:
        access = await app().sharing.authenticate(share_id, request.headers["authorization"][7:])
        source = await app().current_configuration()
        prediction = source.document.input_prediction if source is not None else None
        return access.model_copy(
            update={
                "input_prediction_enabled": prediction is not None and prediction.enabled,
                "input_prediction_acp_enabled": prediction is not None and prediction.acp_enabled,
                "input_prediction_include_workers": prediction is not None and prediction.workers_enabled,
                "send_shortcut": source.document.webui.send_shortcut if source is not None else "enter",
            }
        )

    @guest.get("/threads", response_model=ThreadPage)
    async def shared_threads(
        share_id: str,
        query: Annotated[str | None, Query(max_length=500)] = None,
        coordinator_thread_id: Annotated[str | None, Query(max_length=80)] = None,
        independent_only: bool = False,
        cursor: Annotated[str | None, Query(max_length=4096)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
    ) -> ThreadPage:
        grant = await app().sharing.active(share_id)
        if coordinator_thread_id is not None:
            if grant.scope == "thread" and coordinator_thread_id != grant.target_id:
                raise unavailable()
            if grant.scope == "project":
                await app().sharing.thread(share_id, coordinator_thread_id)
            page = await app().list_threads(
                project_id=grant.target_id if grant.scope == "project" else None,
                exclude_app_threads=True,
                coordinator_thread_id=coordinator_thread_id,
                independent_only=independent_only,
                query=query,
                cursor=cursor,
                limit=limit,
                sort="touched",
            )
        elif grant.scope == "thread":
            detail = await app().sharing.thread(share_id, grant.target_id)
            return ThreadPage(threads=(detail.thread,), total=1)
        else:
            page = await app().list_threads(
                project_id=grant.target_id,
                query=query,
                independent_only=independent_only,
                cursor=cursor,
                limit=limit,
                exclude_app_threads=True,
            )
        return page.model_copy(update={"threads": tuple(guest_thread_summary(thread) for thread in page.threads)})

    @guest.post(
        "/threads",
        response_model=ThreadSummary,
        openapi_extra=_body(SharedThreadCreate),
        dependencies=[Depends(require_prompt)],
    )
    async def shared_create(share_id: str, request: Request) -> ThreadSummary:
        command = await _document(request, SharedThreadCreate)
        return await app().sharing.create_thread(share_id, thread_id=command.thread_id, title=command.title)

    @guest.get("/threads/{thread_id}", response_model=ThreadDetail)
    async def shared_thread(share_id: str, thread_id: str) -> ThreadDetail:
        return await app().sharing.thread(share_id, thread_id, include_display=True)

    @guest.post(
        "/threads/{thread_id}/submit",
        response_model=RootRunReceipt,
        openapi_extra=_body(RootSteerRequest),
        dependencies=[Depends(require_prompt), Depends(browser_submission)],
    )
    async def shared_submit(share_id: str, thread_id: str, request: Request) -> RootRunReceipt:
        document = await _document(request, RootSteerRequest, max_bytes=2 * _MAX_BODY)
        if document.skill_references or (
            document.draft is not None and document.draft.options_update_base64 is not None
        ):
            raise forbidden()
        await app().sharing.thread(share_id, thread_id, prompt=True)
        return await app().submit_thread(
            thread_id=thread_id,
            prompt=document.input(),
            draft=document.draft,
            input_surface="webui",
            ingress="guest_prompt",
        )

    @guest.get("/operations/{receipt_id}", response_model=RootOperationView)
    async def shared_operation(share_id: str, receipt_id: str) -> RootOperationView:
        grant = await app().sharing.active(share_id)
        operation = await app().get_root_operation(receipt_id, guest=True)
        actions = tuple(
            action
            for action in operation.available_actions
            if action == "wait" or (grant.permission == "prompt" and action == "steer")
        )
        return operation.model_copy(update={"available_actions": actions})

    @guest.post(
        "/operations/{receipt_id}/steer",
        response_model=RootControlResult,
        openapi_extra=_body(RootSteerRequest),
        dependencies=[Depends(require_prompt)],
    )
    async def shared_steer(share_id: str, receipt_id: str, request: Request) -> RootControlResult:
        document = await _document(request, RootSteerRequest, max_bytes=2 * _MAX_BODY)
        if document.skill_references or (
            document.draft is not None and document.draft.options_update_base64 is not None
        ):
            raise forbidden()
        operation = await app().get_root_operation(receipt_id)
        await app().sharing.thread(share_id, operation.receipt.thread_id, prompt=True)
        return await app().steer_root_operation(
            receipt_id=receipt_id, message=document.input(), draft=document.draft, allow_acp_interrupt=False, guest=True
        )

    # Explicit read admission reuses the existing serializers and App operations.
    # No prefix proxy or automatic inclusion can expose newly added owner routes.
    guest.add_api_route("/threads/{thread_id}/display", thread_display, methods=["GET"], response_model=DisplayWindow)
    guest.add_api_route(
        "/threads/{thread_id}/display/items/{item_id}/content/{field}",
        thread_display_content,
        methods=["GET"],
        response_model=DisplayValue,
    )
    guest.add_api_route(
        "/threads/{thread_id}/conversation", conversation, methods=["GET"], response_model=TranscriptPage
    )
    guest.add_api_route("/threads/{thread_id}/transcript", transcript, methods=["GET"], response_model=TranscriptPage)
    guest.add_api_route(
        "/threads/{thread_id}/inputs", transcript_inputs, methods=["GET"], response_model=TranscriptInputPage
    )
    guest.add_api_route(
        "/threads/{thread_id}/input-history", input_history, methods=["GET"], response_model=InputHistoryPage
    )
    guest.add_api_route(
        "/threads/{thread_id}/saved-output",
        saved_output,
        methods=["POST"],
        response_model=SavedOutputView,
        openapi_extra=_body(SavedOutputTarget),
    )
    guest.add_api_route("/threads/{thread_id}/children", children, methods=["GET"], response_model=ChildExecutionPage)
    guest.add_api_route(
        "/threads/{thread_id}/children/{execution_id}/saved-output",
        saved_child_output,
        methods=["GET"],
        response_model=SavedChildOutputPage,
    )

    async def guest_context_usage(thread_id: str) -> ContextUsageView:
        view = await context_usage(thread_id)
        return view.model_copy(
            update={"peer_reported_session_cost": None, "peer_usage_coverage": None, "peer_tier": None}
        )

    guest.add_api_route(
        "/threads/{thread_id}/context-usage", guest_context_usage, methods=["GET"], response_model=ContextUsageView
    )
    guest.add_api_route("/threads/{thread_id}/usage", usage, methods=["GET"], response_model=ThreadUsageView)
    guest.add_api_route("/threads/{thread_id}/work", work, methods=["GET"], response_model=ThreadWork)
    guest.add_api_route("/threads/{thread_id}/attachments/{attachment_id}", download_attachment, methods=["GET"])
    guest.add_api_route(
        "/threads/{thread_id}/attachments/{attachment_id}/metadata",
        attachment_metadata,
        methods=["GET"],
        response_model=ThreadAttachment,
    )
    guest.add_api_route(
        "/threads/{thread_id}/attachments",
        upload_attachment,
        methods=["POST"],
        response_model=ThreadAttachment,
        dependencies=[Depends(require_prompt)],
    )

    @guest.post("/threads/{thread_id}/tool-executions/{execution_id}/respond", include_in_schema=False)
    @guest.post("/threads/{thread_id}/tool-executions/{execution_id}/cancel", include_in_schema=False)
    async def guest_tool_execution_mutation() -> JSONResponse:
        return _error("not_found", "Tool execution not found.", 404)

    server.include_router(guest)

    @server.get("/api/openapi.json", include_in_schema=False)
    async def schema() -> JSONResponse:
        return JSONResponse(openapi_document(server))

    @server.get("/{path:path}", include_in_schema=False, response_model=None)
    async def static(path: str) -> Response:
        install_assets = {
            "manifest.webmanifest": "application/manifest+json",
            "sw.js": "text/javascript",
            "icons/icon-192.png": "image/png",
            "icons/icon-512.png": "image/png",
            "icons/icon-maskable-512.png": "image/png",
            "icons/apple-touch-icon.png": "image/png",
        }
        if path in install_assets:
            destination = static_root / path
            if not destination.is_file():
                return _error("not_found", "Asset not found.", 404)
            return FileResponse(destination, media_type=install_assets[path], headers={"Cache-Control": "no-cache"})
        if path.startswith("assets/"):
            destination = (static_root / path).resolve()
            if destination.is_relative_to(static_root.resolve()) and destination.is_file():
                return FileResponse(destination, headers={"Cache-Control": "public, max-age=31536000, immutable"})
            return _error("not_found", "Asset not found.", 404)
        segments = path.split("/")
        recognized = path in {
            "",
            "new",
            "bot",
            "computer",
            "live",
            "setup",
            "settings",
            "projects",
            "settings/resources",
            "settings/source",
            "settings/accounts",
            "settings/catalog",
            "settings/models",
            "settings/notifications",
            "settings/agents",
            "settings/capabilities",
            "settings/environments",
            "settings/envd",
            "settings/runtime",
            "settings/computer",
            "settings/connections",
            "settings/diagnostics",
            "settings/apps",
            "archived",
            "drafts",
            "inbox",
            "memory",
            "usage",
            "schedules",
        } or (
            len(segments) == 2 and segments[0] in {"threads", "projects", "drafts", "schedules"} and bool(segments[1])
        )
        recognized = recognized or (
            len(segments) >= 3 and all(segments[:3]) and (segments[0] == "apps" or segments[:2] == ["settings", "apps"])
        )
        recognized = recognized or (
            len(segments) == 4
            and segments[0] == "schedules"
            and segments[2] == "runs"
            and bool(segments[1])
            and bool(segments[3])
        )
        recognized = recognized or (
            segments[0] == "share"
            and len(segments) in {2, 4}
            and bool(segments[1])
            and (len(segments) == 2 or (segments[2] == "threads" and bool(segments[3])))
        )
        if not recognized:
            return _error("not_found", "Route not found.", 404)
        index = static_root / "index.html"
        if not index.is_file():
            return _error(
                "assets_unavailable",
                "Bundled browser assets are unavailable. Build frontend/apps/a13n-harness-ui before source development.",
                503,
            )
        import_map = static_root / "app-importmap.json"
        shell: bytes | None = None
        script_hash = ""
        if segments[0] != "share" and import_map.is_file():

            def add_import_map() -> tuple[bytes | None, str]:
                data = import_map.read_bytes()
                html = index.read_bytes()
                # Insert a build-owned map before every module script. Never embed plugin-provided strings.
                if b"</script" in data.lower() or b"<head>" not in html:
                    return None, ""
                script = b'<script type="importmap">' + data + b"</script>"
                return html.replace(b"<head>", b"<head>" + script, 1), " " + import_map_csp(data)

            shell, script_hash = await to_thread.run_sync(add_import_map)
        headers = {
            "Cache-Control": "no-cache",
            "Content-Security-Policy": (
                "default-src 'self'; connect-src 'self'; "
                # Remote image origins used by a13n-ui's brand registry.
                # Script, connection and sandbox policies remain unchanged.
                "img-src 'self' data: blob: https://cdn.jsdelivr.net https://svgl.app "
                "https://cdn.simpleicons.org https://deepwiki.com https://composio.dev "
                "https://parallel.ai https://serpapi.com https://www.tinyfish.ai https://specstream.ai "
                "https://e2b.dev https://modal.com https://framerusercontent.com "
                f"https://fly.io {model_logo_origins}; media-src 'self' blob:; "
                "style-src 'self' 'unsafe-inline'; "
                # The bundled Mermaid renderer is loaded in an opaque sandboxed iframe.
                f"script-src 'self'{script_hash}; frame-ancestors 'none'; base-uri 'none'; frame-src 'self'"
                + (f" {origin(sandbox_url.removesuffix('/sandbox.html'))}" if sandbox_url is not None else "")
            ),
        }
        return (
            Response(shell, headers=headers, media_type="text/html")
            if shell is not None
            else FileResponse(index, headers=headers)
        )

    return server


def openapi_document(server: FastAPI) -> dict[str, Any]:
    """Lift strict JSON request definitions into one generated schema authority."""
    document = server.openapi()
    components = document.setdefault("components", {}).setdefault("schemas", {})
    for model in (
        InteractiveAuthentication,
        RealtimeCommand,
        RealtimeFrame,
        RealtimePing,
        VoiceCommand,
        VoiceOwner,
        VoicePing,
        TerminalCommand,
        TerminalFrame,
        DraftCommand,
        DraftFrame,
        PresenceReport,
        PresenceFrame,
        PresencePing,
        PointerReport,
        PointerFrame,
        ErrorEnvelope,
    ):
        schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
        components.update(schema.pop("$defs", {}))
        components[model.__name__] = schema
    document["x-interactive"] = {
        "authentication": {"$ref": "#/components/schemas/InteractiveAuthentication"},
        "voice": {
            "path": "/api/voice/connect",
            "owner": {"$ref": "#/components/schemas/VoiceOwner"},
            "input": {"$ref": "#/components/schemas/VoiceCommand"},
            "output": {"$ref": "#/components/schemas/VoiceSnapshot"},
            "heartbeat": {"$ref": "#/components/schemas/VoicePing"},
        },
        "realtime": {
            "path": "/api/realtime/connect",
            "input": {"$ref": "#/components/schemas/RealtimeCommand"},
            "output": {"$ref": "#/components/schemas/RealtimeFrame"},
            "heartbeat": {"$ref": "#/components/schemas/RealtimePing"},
        },
        "presence": {
            "path": "/api/presence/connect",
            "input": {"$ref": "#/components/schemas/PresenceReport"},
            "output": {"$ref": "#/components/schemas/PresenceFrame"},
            "heartbeat": {"$ref": "#/components/schemas/PresencePing"},
            "pointer_input": {"$ref": "#/components/schemas/PointerReport"},
            "pointer_output": {"$ref": "#/components/schemas/PointerFrame"},
            "error": {"$ref": "#/components/schemas/ErrorEnvelope"},
            "report_timeout_seconds": PRESENCE_TIMEOUT_SECONDS,
        },
        "draft": {
            "path": "/api/threads/{thread_id}/draft/connect",
            "input": {"$ref": "#/components/schemas/DraftCommand"},
            "output": {"$ref": "#/components/schemas/DraftFrame"},
            "error": {"$ref": "#/components/schemas/ErrorEnvelope"},
        },
        "new_draft": {
            "path": "/api/new-drafts/{draft_id}/connect",
            "input": {"$ref": "#/components/schemas/DraftCommand"},
            "output": {"$ref": "#/components/schemas/DraftFrame"},
            "error": {"$ref": "#/components/schemas/ErrorEnvelope"},
        },
        "terminal": {
            "path": "/api/host/terminals/{terminal_id}/connect",
            "input": {"$ref": "#/components/schemas/TerminalCommand"},
            "output": {"$ref": "#/components/schemas/TerminalFrame"},
            "error": {"$ref": "#/components/schemas/ErrorEnvelope"},
        },
    }
    for path in document["paths"].values():
        for operation in path.values():
            body = operation.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            if body is not None:
                components.update(body.pop("$defs", {}))
                if "title" in body:
                    components[body["title"]] = body
                    operation["requestBody"]["content"]["application/json"]["schema"] = {
                        "$ref": f"#/components/schemas/{body['title']}"
                    }
    # MCP App snapshots expose ObjectRef. Internal directory edges never cross that boundary.
    components["ObjectKind"]["enum"] = [kind.value for kind in ObjectKind if kind != ObjectKind.display_directory]
    return document


async def run(
    app_factory: AppFactory,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    api_key: str | None = None,
    dangerously_bypass_permission: bool = False,
    no_update_check: bool = False,
) -> None:
    """Serve in the foreground; disconnecting browsers never ends this owner."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise HarnessUiError("--host requires an IPv4 or IPv6 address.", code="webui_host_invalid") from None
    if api_key is None:
        api_key = os.environ.get("A13N_HARNESS_UI_API_KEY")
    if dangerously_bypass_permission and api_key is not None:
        raise HarnessUiError(
            "--dangerous-skip-permissions cannot be combined with a CLI or environment API key.",
            code="webui_access_conflict",
        )
    if api_key == "":
        raise HarnessUiError("--apikey or A13N_HARNESS_UI_API_KEY cannot be empty.", code="webui_key_invalid")
    generated = api_key is None and not dangerously_bypass_permission
    selected_key = None if dangerously_bypass_permission else (api_key or secrets.token_urlsafe(32))
    browser_ip = ("::1" if address.version == 6 else "127.0.0.1") if address.is_unspecified else host
    browser_host = f"[{browser_ip}]" if address.version == 6 else browser_ip
    url = f"http://{browser_host}:{port}/"
    click.echo(f"WebUI {__version__}: {url}")
    if dangerously_bypass_permission:
        click.echo("WARNING: API authentication is disabled. Every reachable client has full App access.", err=True)
    elif generated:
        assert selected_key is not None
        click.echo(f"API key: {selected_key}\nOpen: {url}#api_key={quote(selected_key, safe='')}")
    else:
        click.echo("Using supplied API key (not echoed). Shell history and process arguments may expose it.", err=True)
    if not address.is_loopback:
        click.echo(
            "WARNING: non-loopback plain HTTP grants shared instance access on a trusted network, not tenant isolation. Use external TLS when needed.",
            err=True,
        )
    stopping = Event()
    server = create_webui(
        app_factory, api_key=selected_key, host=host, stopping=stopping, no_update_check=no_update_check
    )
    await WebUIServer(
        uvicorn.Config(
            server,
            host=host,
            port=port,
            access_log=False,
            log_config=None,
            log_level="warning",
            timeout_graceful_shutdown=3,
            ws="websockets-sansio",
            ws_max_size=1024 * 1024,
            ws_ping_interval=20.0,
            ws_ping_timeout=60.0,
        ),
        stopping=stopping,
        app_shutdown=lambda: server.state.shutdown,
    ).serve()
