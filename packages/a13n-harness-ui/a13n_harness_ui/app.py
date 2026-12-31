"""Process-local application boundary shared by Harness UI surfaces."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from functools import cache, partial
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

import httpx2
from a13n_harness import HarnessInstrumentation, PluginPostRunContext, RunConfiguration
from a13n_harness.content import ContentItem, ContentMetadata
from a13n_harness.environment import EnvironmentRunExtensionFactory
from a13n_harness.errors import ModelResolutionError
from a13n_harness.http import outbound_tls_verify
from a13n_harness.input import RunInputValue
from a13n_harness.model_catalog_updates import run_official_model_updates
from a13n_harness.models.codex_live import CodexLiveModel
from a13n_harness.plugin_factories import HarnessPluginFactory
from a13n_harness.providers.environment.definition import EnvironmentProviderDefinition
from a13n_harness.providers.environment.remote_envd.pairing import PairingChallenge, PairingRequest, PairingResponse
from a13n_harness.providers.memory import DirectoryFileStore, MemoryStoreError
from a13n_harness.providers.model.oauth import GrokCredentials
from a13n_harness.usage import RunUsageSummary
from a13n_logging import get_logger
from anyio import (
    CancelScope,
    CapacityLimiter,
    Event,
    Lock,
    WouldBlock,
    create_task_group,
    fail_after,
    move_on_after,
    sleep,
    to_thread,
)
from anyio.abc import TaskGroup
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter
from pydantic_ai import BinaryContent, ToolReturn, prices
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import TextContent, UserContent

from a13n_harness_ui._json_chunks import iter_json_chunks
from a13n_harness_ui.acp_auth import (
    ACP_SETUP_AUTH_SCOPE,
    AcpAuthRequest,
    AcpAuthStatus,
    AcpPresetAuthRequest,
    acp_auth,
    auth_input_scope,
)
from a13n_harness_ui.acp_sessions import (
    AcpCommand,
    AcpOption,
    AcpOptionChange,
    AcpOptionPreviewChange,
    AcpOptionSelection,
    AcpOptionsPreview,
    AcpSessions,
    resolve_local_transport,
)
from a13n_harness_ui.acp_usage import AcpAgentUsage, AcpUsageCache, probe_acp_usage
from a13n_harness_ui.app_cards import AppCard
from a13n_harness_ui.app_plugin_types import AppHost, AppIngress, AppPluginConfiguration, AppPluginDiagnostic
from a13n_harness_ui.app_plugins import AppPluginCatalog
from a13n_harness_ui.background_input import background_input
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
    HostBrowsers,
)
from a13n_harness_ui.browser_setup import BrowserScan, BrowserSetup, scan_browsers
from a13n_harness_ui.chat_titles import (
    TitleMessage,
    generate_title,
    title_message_from_entry,
    title_message_from_prompt,
)
from a13n_harness_ui.compaction import BackgroundCompaction
from a13n_harness_ui.composition import (
    AgentCompositionResolver,
    CompositionAcceptanceService,
    ResolvedRunComposition,
    RunCompositionService,
    ThreadCompositionSelection,
)
from a13n_harness_ui.composition.models import ResolvedMcpRecipe, ResolvedModelRecipe
from a13n_harness_ui.composition.resolver import run_configuration_for
from a13n_harness_ui.computer import ComputerService
from a13n_harness_ui.computer_models import (
    QUICK_MODEL_SPECS_BY_ID,
    ComputerModelChoice,
    ComputerQuickModelRequest,
    computer_api_key,
    computer_model_choice,
    provider_key_source,
    provider_reusable_model,
    route_matches_preset,
)
from a13n_harness_ui.configuration import (
    ConfigurationMutationResult,
    ExternalSubagentImportCandidate,
    ExternalSubagentImportPreview,
    ExternalSubagentProduct,
    ExternalSubagentScope,
    LoadedHarnessUiConfiguration,
    ResourceMutationRequest,
    apply_external_subagent_import,
    canonical_digest,
    configuration_tree_fingerprint,
    delete_configuration_source,
    empty_harness_ui_configuration,
    load_harness_ui_configuration,
    mutate_configuration_source,
    preview_external_subagent_import,
)
from a13n_harness_ui.configuration.mcp_connection import (
    McpConnection,
    McpConnectionUpdate,
    connection_mutation,
    connection_settings,
)
from a13n_harness_ui.configuration.mcp_tools import (
    McpToolDescriptor,
    McpToolSelection,
    McpToolSettings,
    discover_tools,
    selection_mutation,
    tool_settings,
)
from a13n_harness_ui.configuration.models import (
    AcpAgentResource,
    ApiKeyAuthentication,
    BrowserConfiguration,
    ComposerSendShortcut,
    DeviceResource,
    McpRemoteTransport,
    ModelResource,
    PairedDeviceAuthentication,
    ProjectResource,
    SubscriptionGroupMember,
    SubscriptionGroupResource,
    WebUiShortcutsConfiguration,
)
from a13n_harness_ui.configuration.mutation import validate_configuration_source
from a13n_harness_ui.configuration.setup import (
    SETUP_DIRECTORIES,
    SetupPreview,
    SetupPublication,
    SetupSelection,
    preview_setup,
    publish_setup,
)
from a13n_harness_ui.configuration.views import (
    AgentToolSearchView,
    ConfigurationSourceCatalog,
    ConfigurationSourceView,
    ConfigurationValidation,
    agent_tool_search_view,
    source_catalog,
    source_view,
)
from a13n_harness_ui.configuration_inspection import (
    CapturedConfiguration,
    ThreadConfigurationInspection,
    captured_configuration,
)
from a13n_harness_ui.content_plugins import ContentPluginStore
from a13n_harness_ui.device_browser import DeviceBrowserPrepare, DeviceBrowserStatus, PendingTunnel
from a13n_harness_ui.device_pairing import DevicePairings
from a13n_harness_ui.devices import DeviceAttachment, DeviceConnections, DeviceInfo, DeviceSummary
from a13n_harness_ui.display_reader import DisplayAccess, DisplayValue, DisplayWindow, context_header
from a13n_harness_ui.envd_runtime import EnvdRuntimeManager, EnvdStatus
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch, default_local_root
from a13n_harness_ui.environment_monitoring import (
    EnvironmentMonitoring,
    MonitoringCatalog,
    MonitoringDetail,
    MonitoringSource,
)
from a13n_harness_ui.environment_profiles import (
    BUILT_IN_ENVIRONMENT_PROFILES,
    LocalProfileId,
    built_in_environment_profile,
)
from a13n_harness_ui.environment_runtime import (
    EnvironmentRunService,
    EnvironmentSnapshotReconstructor,
    ProviderRuntimeFactory,
)
from a13n_harness_ui.errors import (
    AppStateError,
    ConfigurationError,
    HarnessUiError,
    LivePresentationError,
    RunCoordinationError,
    StoreConflictError,
    StoreIntegrityError,
    ThreadError,
)
from a13n_harness_ui.extensions import (
    CatalogReference,
    EnvironmentProjectAdapter,
    HarnessUiExtensionCatalog,
)
from a13n_harness_ui.external_context import ExternalContext
from a13n_harness_ui.file_context import (
    context_text,
)
from a13n_harness_ui.goal import GoalMode, GoalView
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
    FileStream,
    FileText,
    HostFiles,
)
from a13n_harness_ui.host_git import GitCaptureRequest, GitDiff, GitDiffRequest, GitDiscovery, GitStatus, HostGit
from a13n_harness_ui.host_terminal import HostTerminal, TerminalCreate, TerminalSession, TerminalView
from a13n_harness_ui.inbox import InboxController
from a13n_harness_ui.input_prediction import (
    InputPredictionPlugin,
    PredictionSource,
    conversation_reference,
    memory_reference,
    predict_standalone,
    prediction_reference,
    thread_reference,
    thread_supports_prediction,
)
from a13n_harness_ui.latency import submit_phase
from a13n_harness_ui.live import (
    HarnessUiLiveHub,
    HarnessUiSummaryHub,
    LiveCursor,
    LiveSubscription,
    RootStreamReplay,
    SummaryCursor,
    SummarySubscription,
)
from a13n_harness_ui.mcp_apps.models import AppPresentation, AppReference
from a13n_harness_ui.mcp_apps.owners import CurrentOwners
from a13n_harness_ui.mcp_oauth.models import AuthorizationStatus, AuthorizationTarget, OAuthError
from a13n_harness_ui.mcp_oauth.service import McpOAuth
from a13n_harness_ui.mcp_runtime.connections import Connections as HostConnections
from a13n_harness_ui.mcp_runtime.inputs import Inputs, McpInputRequestView, McpInputResponse, McpIntegrationView
from a13n_harness_ui.memory import MemoryOrganizationRun, memory_scopes
from a13n_harness_ui.memory_organization import MemoryOrganizationStatus, MemoryOrganizer
from a13n_harness_ui.model_accounts import (
    AccountProjection,
    AccountStoreError,
    CodexAccountStore,
    CodexLoginCallback,
    GrokAccountStore,
    GrokLoginCallback,
    Provider,
)
from a13n_harness_ui.model_accounts.api_keys import ApiKeyInput, ApiKeyStatus, ApiKeyStore
from a13n_harness_ui.model_accounts.chatgpt import ChatGPTAccountStore
from a13n_harness_ui.question_receipts import bound_question_receipts
from a13n_harness_ui.schedules.controller import ScheduleController
from a13n_harness_ui.shutdown import Shutdown
from a13n_harness_ui.web_providers import WebProviderCatalogView, describe_web_providers

if TYPE_CHECKING:
    from a13n_envd_client.eip.v1 import DirectoryListResult
    from a13n_envd_client.websocket import WebSocketConnection
    from a13n_harness.tool_execution import StoredToolExecution
    from pydantic_ai.models import Model

    from a13n_harness_ui.app_plugin_web import AppWebRuntime
    from a13n_harness_ui.composition.reconstruction import AgentReconstructor
    from a13n_harness_ui.device_browser import BrowserStopAction
    from a13n_harness_ui.device_transport import DeviceWebSocket
    from a13n_harness_ui.mcp_apps.context import AppContext, AppContextReference, AppContextUpdate
    from a13n_harness_ui.mcp_apps.messages import AppMessageReceipt, AppMessageRequest
    from a13n_harness_ui.mcp_apps.operations import AppOperation, AppOperations, AppToolRequest, AppView
    from a13n_harness_ui.mcp_apps.resources import AppResourceRequest
    from a13n_harness_ui.mcp_apps.snapshots import AppSnapshots
    from a13n_harness_ui.mcp_oauth.login import Logins as McpLogins
    from a13n_harness_ui.session_mcp import InboundAcpScope
    from a13n_harness_ui.storage.drafts import StoredDraft

from a13n_harness.context import AgentContext
from a13n_harness.providers.model.oauth.models import ModelAuthenticationError

from a13n_harness_ui.bot import BotController
from a13n_harness_ui.bot_models import BOT_THREAD_ID, BotInput, BotSubmit
from a13n_harness_ui.connector_models import ConnectorConfiguration
from a13n_harness_ui.connectors.models import Instance, SetupCommand, SetupSnapshot
from a13n_harness_ui.connectors.runtime import Connectors
from a13n_harness_ui.connectors.sdk import Definition as ConnectorDefinition
from a13n_harness_ui.dictation import (
    DictationChunkInput,
    DictationChunkResult,
    DictationContext,
    DictationFinalizeInput,
    DictationInput,
    DictationReference,
    DictationResult,
    decode_audio,
    polish_subscription,
    recognize_subscription,
    transcribe_audio,
    transcribe_subscription,
)
from a13n_harness_ui.dictation_workspace import local_workspace_reference, workspace_reference_json
from a13n_harness_ui.model_accounts.codex import BoundCodexCredentialSource
from a13n_harness_ui.model_accounts.copilot import CopilotAccountStore, CopilotLoginCallback
from a13n_harness_ui.model_accounts.login import LoginRequest, LoginSessions, LoginStatus
from a13n_harness_ui.model_accounts.managed import SubscriptionAccount, SubscriptionAccounts
from a13n_harness_ui.model_accounts.models import AccountCandidate, AccountSelection, Availability, RequiredAction
from a13n_harness_ui.model_accounts.provider_usage import CopilotUsage, read_copilot_usage
from a13n_harness_ui.model_accounts.subscriptions import (
    SubscriptionAccountCreate,
    SubscriptionAccountUpdate,
    SubscriptionAccountView,
    SubscriptionCatalog,
)
from a13n_harness_ui.model_accounts.usage import (
    CodexUsage,
    CodexUsageClient,
    ResetRequest,
    ResetResult,
    UsageSignInRequired,
)
from a13n_harness_ui.model_accounts.usage_cache import SubscriptionUsage, UsageSnapshot
from a13n_harness_ui.model_authoring import (
    SUBSCRIPTION_CONNECTIONS,
    ModelChoice,
    ModelChoices,
    ModelOptions,
    ModelOptionsRequest,
    ModelRecipe,
    ModelRecipeRequest,
    model_connections,
    model_options,
    plugin_account_connection,
    plugin_connection,
    plugin_model_choice,
    prepare_model,
)
from a13n_harness_ui.model_catalog import ModelCatalog, ModelCatalogSnapshot
from a13n_harness_ui.model_presets import API_PROVIDERS
from a13n_harness_ui.model_prompt_cache import apply_prompt_cache_defaults
from a13n_harness_ui.model_providers import AccountContext, ModelProviderPlugin
from a13n_harness_ui.model_providers.credentials import PluginAccountStore, PluginCredentialSource
from a13n_harness_ui.model_providers.google_ai_plan import (
    SCHEME as GOOGLE_AI_PLAN,
)
from a13n_harness_ui.model_providers.google_ai_plan import (
    GoogleAIPlanClient,
    GoogleAIPlanClientStatus,
    GoogleAIPlanInferenceStatus,
    GoogleAIPlanInferenceUpdate,
    GoogleAIPlanPlugin,
)
from a13n_harness_ui.model_providers.transport import provider_http_client
from a13n_harness_ui.model_runtime import (
    ChatGPTSubscriptionSource,
    CopilotSubscriptionSource,
    HarnessUiModelResolver,
    ManagedSubscriptionSource,
    PluginSubscriptionSource,
    SubscriptionSource,
    model_recipe_id,
)
from a13n_harness_ui.observation import open_observation
from a13n_harness_ui.page_presence import (
    ChangesPage,
    ConversationPage,
    FilePage,
    PageFocus,
    PagePresence,
    PresenceFrame,
    PresenceReport,
    ProjectPage,
    ResourcePage,
    TerminalPage,
    WorkbenchPage,
)
from a13n_harness_ui.pending_prompt import SubmittedPrompt
from a13n_harness_ui.push_models import PushConfiguration, PushSubscriptionInput, PushSubscriptionView, PushTestResult
from a13n_harness_ui.restart import GracefulRestart
from a13n_harness_ui.restart_recovery import recover_restart
from a13n_harness_ui.root_execution import RootRunAdmission, RootRunExecutor
from a13n_harness_ui.root_input import detach_input
from a13n_harness_ui.root_inputs import InputDelivery, StrictRootInputs
from a13n_harness_ui.root_run import _DELETE_STOP_SECONDS, MessageEditAdmission, RootRunCoordinator
from a13n_harness_ui.runtime_diagnostics import GcTracker, RuntimeDiagnostics, component_counts, runtime_snapshot
from a13n_harness_ui.saved_output_models import (
    SavedChildOutputPage,
    SavedOutputTarget,
    SavedOutputView,
    SavedToolOutputTarget,
    SavedToolOutputView,
)
from a13n_harness_ui.saved_outputs import SavedOutputs
from a13n_harness_ui.settings import HarnessUiSettings
from a13n_harness_ui.setup import (
    EnvironmentReadiness,
    SetupProvider,
    SetupStatus,
    preflight_environment,
)
from a13n_harness_ui.shared_drafts import (
    CachedInputPrediction,
    DraftCapture,
    DraftCommand,
    DraftSummary,
    NewDraftCreate,
    NewDraftDetail,
    NewDraftPatch,
    NewDraftPromoted,
    NewDraftPromoteRequest,
    NewDraftSummary,
    SharedDraft,
    composer_document,
    composer_preview,
    composer_ready_attachment_ids,
    initial_new_draft_documents,
)
from a13n_harness_ui.sharing import Sharing
from a13n_harness_ui.side import SideBoundary, SideEvent, SideFrame, SideSessionManager
from a13n_harness_ui.skill_input import prepare_skill_input
from a13n_harness_ui.storage import (
    LocalStore,
    ObjectRef,
    Thread,
    ThreadConfigurationMutation,
    open_local_store,
)
from a13n_harness_ui.storage import (
    ThreadConfigurationPatch as StoredThreadConfigurationPatch,
)
from a13n_harness_ui.storage.contracts import ResolvedThreadConfiguration, ThreadExecution
from a13n_harness_ui.storage.retention import RetentionPlan, RetentionSweep
from a13n_harness_ui.storage.shares import ShareRepository
from a13n_harness_ui.storage.usage import ThreadUsageReporter, ThreadUsageView
from a13n_harness_ui.storage.usage_analytics import UsageAnalyticsView, UsageQuery
from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator
from a13n_harness_ui.surface_context import append_surface_provenance
from a13n_harness_ui.surfaces import (
    ActiveWorkSummary,
    BranchPoints,
    BranchRequest,
    ChildControlResult,
    ChildExecutionPage,
    ConfigurationProvenance,
    ContextUsageView,
    DecisionBatchView,
    DecisionDeadlineView,
    DecisionResponseBatch,
    DisplayQuery,
    EnvironmentProfileSummary,
    ExternalToolResult,
    HostActivitySnapshot,
    InputHistoryPage,
    InputPreviewPage,
    LaunchProjectResolution,
    McpInputDeadlineView,
    MemoryFileEntry,
    MemoryFileText,
    MessageEditReceipt,
    MessageEditSelection,
    NewThreadDefaults,
    NotePage,
    ProjectDefaultsApply,
    ProjectDefaultsPreview,
    ProjectPathCompletionPage,
    ProjectSummary,
    QuestionResponse,
    ReviewView,
    RootControlResult,
    RootOperationStatus,
    RootOperationView,
    RootRunReceipt,
    RunModelOverrides,
    SkillCatalogView,
    SkillReference,
    TaskPage,
    ThreadActivityPage,
    ThreadActivityView,
    ThreadConfigurationMutationInput,
    ThreadConfigurationResolution,
    ThreadDeferredResponse,
    ThreadDeletionPreview,
    ThreadDetail,
    ThreadFocusSnapshot,
    ThreadMetadataMutation,
    ThreadMetadataPatch,
    ThreadPage,
    ThreadReadAcknowledgement,
    ThreadRole,
    ThreadSelectorCatalog,
    ThreadSummary,
    ThreadWork,
    ToolExecutionOutputView,
    ToolExecutionResponse,
    ToolExecutionView,
    TranscriptInputPage,
    TranscriptPage,
)
from a13n_harness_ui.terminal_projection import TerminalProjectionService
from a13n_harness_ui.thread_capability import ThreadCollaborationCapability, ThreadLinksCapability, ThreadToolController
from a13n_harness_ui.thread_files import (
    MAX_ATTACHMENTS,
    MAX_INPUT_BYTES,
    AttachmentUpload,
    ComposerAttachmentReference,
    ComposerInput,
    ThreadAttachment,
    ThreadFiles,
)
from a13n_harness_ui.thread_link_models import ThreadLinkKind, ThreadLinksView
from a13n_harness_ui.thread_links import WORKTREE_PRESET, LinkRefresh, ThreadLinks
from a13n_harness_ui.thread_projection import ThreadProjectionService
from a13n_harness_ui.thread_service import (
    MessageRewind,
    RootThreadDefaults,
    ThreadService,
    check_thread_model_controls,
    configured_agent_source,
    resolve_thread_configuration,
)
from a13n_harness_ui.thread_work import ThreadWorkService
from a13n_harness_ui.tool_executions import ToolExecutions, execution_view
from a13n_harness_ui.voice import VoiceController
from a13n_harness_ui.web_push import WebPush
from a13n_harness_ui.working_directories import project_working_directories

_DICTATION_REFERENCE_SECONDS = 0.1
_LOCK_BACKLOG_INTERVAL_SECONDS = 1.0


def _global_guidance(source: LoadedHarnessUiConfiguration) -> str:
    return next(
        (
            item.content
            for item in source.sources
            if item.relative_path == "AGENTS.md" and item.resource_kind == "instructions"
        ),
        "",
    )


@dataclass(frozen=True, slots=True)
class HarnessUiIntegrations:
    """Explicit trusted Host registrations fixed for one App lifetime."""

    capabilities: Mapping[str, type[AbstractCapability[Any]]] = field(default_factory=dict)
    environment_providers: tuple[EnvironmentProviderDefinition, ...] = ()
    environment_adapters: tuple[EnvironmentProjectAdapter, ...] = ()
    harness_plugin_factories: tuple[HarnessPluginFactory, ...] = ()
    environment_run_extension_factories: tuple[EnvironmentRunExtensionFactory, ...] = ()
    provider_runtime_factories: Mapping[str, ProviderRuntimeFactory] = field(default_factory=dict)
    connectors: tuple[ConnectorDefinition, ...] = ()
    model_providers: tuple[ModelProviderPlugin, ...] = ()


class AppState(StrEnum):
    """Observable lifecycle state for one Harness UI App."""

    starting = "starting"
    ready = "ready"
    stopping = "stopping"
    closed = "closed"


class AppStatus(BaseModel):
    """Detached application health and accepted-source projection."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    state: AppState
    object_count: int = Field(ge=0)
    accepted_generation_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    candidate_error_code: str | None = None
    candidate_error_message: str | None = None
    content_plugin_diagnostics: tuple[str, ...] = ()
    capability_warnings: tuple[str, ...] = ()
    app_plugin_diagnostics: tuple[AppPluginDiagnostic, ...] = ()
    memory_organization: MemoryOrganizationStatus | None = None
    input_prediction_enabled: bool = False
    input_prediction_acp_enabled: bool = False
    input_prediction_include_workers: bool = False
    send_shortcut: ComposerSendShortcut = "enter"
    shortcuts: WebUiShortcutsConfiguration = Field(default_factory=WebUiShortcutsConfiguration)
    coordinator_by_default: bool = False
    inbox_auto_mark_read: bool = True


@dataclass(frozen=True, slots=True)
class ThreadWatch:
    snapshot: ThreadFocusSnapshot
    events: LiveSubscription
    root_stream: RootStreamReplay | None = None


def _create_missing_project_roots(project: ProjectResource) -> None:
    """Create absent local roots from the App process so they inherit its ownership.

    The Add folder flow accepts a path that does not exist yet. Creating it here, inside
    the process that owns the Project, keeps the directory owned by the account running
    Harness UI instead of leaving it to a later Run or to an operator-owned parent such as
    a mounted volume root. Existing roots are left untouched.
    """
    for root in project.roots:
        try:
            Path(root.path).mkdir(exist_ok=True)
        except FileNotFoundError as exc:
            raise AppStateError(
                f"Project root {root.path} does not exist and its parent directory is missing.",
                code="project_root_unavailable",
            ) from exc
        except FileExistsError as exc:
            raise AppStateError(
                f"Project root {root.path} exists and is not a directory.",
                code="project_root_unavailable",
            ) from exc
        except OSError as exc:
            raise AppStateError(
                f"Project root {root.path} cannot be created: {exc.strerror or exc}.",
                code="project_root_unavailable",
            ) from exc


def _cwd_project_ids(source: LoadedHarnessUiConfiguration, directory: str) -> tuple[str, ...]:
    return tuple(
        sorted(
            project.id for project in source.projects.values() if project.roots and project.roots[0].path == directory
        )
    )


def _cwd_project_id(source: LoadedHarnessUiConfiguration, directory: str) -> str | None:
    matches = _cwd_project_ids(source, directory)
    if len(matches) > 1:
        raise AppStateError(
            "Multiple Projects use this default directory. Resume a specific session or edit the Project roots.",
            code="project_ambiguous",
        )
    return matches[0] if matches else None


def _new_cwd_project_id(directory: str) -> str:
    return "project-cwd-" + hashlib.sha256(directory.encode()).hexdigest()[:20]


def _bounded_json_preview(value: object, limit: int) -> tuple[str, bool]:
    """Keep only the requested JSON prefix, including for large nested strings."""
    parts: list[str] = []
    remaining = limit
    for chunk in iter_json_chunks(value, sort_keys=False):
        text = bytes(chunk).decode()
        if len(text) > remaining:
            if remaining:
                parts.append(text[:remaining])
            return "".join(parts), True
        parts.append(text)
        remaining -= len(text)
    return "".join(parts), False


@dataclass(slots=True)
class _NewDraftLock:
    lock: Lock = field(default_factory=Lock)
    users: int = 0


class HarnessUiApp:
    """The only application boundary shared by Harness UI surfaces."""

    def __init__(
        self,
        settings: HarnessUiSettings,
        store: LocalStore,
        *,
        configuration_path: Path | None,
        catalog: HarnessUiExtensionCatalog,
        configurations: CompositionAcceptanceService,
        threads: ThreadService,
        projections: ThreadProjectionService,
        terminal_projections: TerminalProjectionService,
        host_git: HostGit,
        thread_links: ThreadLinks,
        work: ThreadWorkService,
        root_runs: RootRunCoordinator,
        root_executor: RootRunExecutor,
        acp_sessions: AcpSessions,
        tool_executions: ToolExecutions,
        thread_files: ThreadFiles,
        draft_files: ThreadFiles | None = None,
        subagent_operator: HarnessUiSubagentOperator,
        live_hub: HarnessUiLiveHub,
        summary_hub: HarnessUiSummaryHub,
        copilot_account: CopilotAccountStore,
        chatgpt_account: ChatGPTAccountStore,
        codex_account: CodexAccountStore | None,
        codex_account_error: AccountStoreError | None,
        rediscover_accounts: Callable[
            [], Awaitable[tuple[CodexAccountStore | None, GrokAccountStore | None, dict[Provider, AccountStoreError]]]
        ],
        resolve_sandbox_executable: Callable[[], Awaitable[Path]],
        envd: EnvdRuntimeManager,
        devices: DeviceConnections,
        environment_monitoring: EnvironmentMonitoring,
        grok_account: GrokAccountStore | None,
        grok_account_error: AccountStoreError | None,
        codex_login: CodexLoginCallback | None,
        grok_login: GrokLoginCallback | None,
        copilot_login: CopilotLoginCallback | None,
        subscription_sources: dict[str, SubscriptionSource] | None = None,
        candidate_error: HarnessUiError | None = None,
        browsers: HostBrowsers | None = None,
        share_computer: bool = False,
        web_push: WebPush | None = None,
        restart_coordinator: GracefulRestart,
        memory_organizer: MemoryOrganizer,
        mcp_apps: AppSnapshots | None = None,
        mcp_operations: AppOperations | None = None,
        mcp_connections: HostConnections | None = None,
        mcp_inputs: Inputs | None = None,
        mcp_oauth: McpOAuth | None = None,
        mcp_logins: McpLogins | None = None,
        compaction: BackgroundCompaction | None = None,
        app_plugins: AppPluginCatalog | None = None,
        host: AppHost = "embedded",
    ) -> None:
        self._host = host
        self._browsers = browsers
        if browsers is not None:
            browsers.handback.deliver = self._deliver_browser_handback
        self._compaction = compaction
        self._acp_sessions = acp_sessions
        self._settings = settings
        self.shutdown = Shutdown()
        self._mcp_apps = mcp_apps
        self._mcp_oauth = mcp_oauth
        self.mcp_logins = mcp_logins
        self._mcp_connections = mcp_connections or (mcp_apps.connections if mcp_apps else None)
        self._mcp_inputs = mcp_inputs
        self._acp_auth_active: set[str] = set()
        self._acp_usage_cache = AcpUsageCache()
        self._mcp_operations = mcp_operations
        self._mcp_app_owners = (
            mcp_operations.owners
            if mcp_operations is not None
            else CurrentOwners(
                store, configurations, AgentCompositionResolver(catalog, host_mode="webui" if mcp_apps else "local")
            )
        )
        self._restart = restart_coordinator
        self._memory_organizer = memory_organizer
        self._voice: VoiceController | None = None
        self._bot: BotController | None = None
        self._inbox: InboxController | None = None
        self._schedules: ScheduleController | None = None
        self._thread_tools: ThreadToolController | None = None
        self._connectors: Connectors | None = None
        self._web_push = web_push
        self._store = store
        self.sharing = Sharing(self, ShareRepository(store.database.sessions))
        self._saved_outputs = SavedOutputs(store)
        self._api_keys = ApiKeyStore(store.layout.root / "auth.json")
        self._model_catalog = ModelCatalog()
        self._logins: LoginSessions | None = None
        self._configuration_path = configuration_path
        self._content_plugin_root = store.layout.content_plugins
        self._subscription_sources = subscription_sources
        self._catalog = catalog
        self.app_plugins = app_plugins or AppPluginCatalog(AppPluginConfiguration(), host="embedded")
        self.app_runtime: AppWebRuntime | None = None
        self._discovered_models: dict[str, tuple[ModelChoice, ...]] = {}
        self._configurations = configurations
        self._threads = threads
        self._projections = projections
        self._terminal_projections = terminal_projections
        self._work = work
        self._thread_files = thread_files
        self._draft_files = draft_files or ThreadFiles(
            store.layout.root,
            namespace="drafts",
            retention_seconds=30 * 86400,
        )
        self._host_files = HostFiles(enabled=share_computer)
        self._host_git = host_git
        self._thread_links = thread_links
        self._host_terminal = HostTerminal(enabled=share_computer)
        self._shared_drafts: dict[str, SharedDraft] = {}
        self._new_shared_drafts: dict[str, SharedDraft] = {}
        self._new_draft_locks: dict[str, _NewDraftLock] = {}
        self._new_draft_summary_state: dict[str, tuple[str, int, bool]] = {}
        self._shared_drafts_lock = Lock()
        self._background_tasks: TaskGroup | None = None
        self._empty_draft_grace_seconds = 3.0
        self._page_presence = PagePresence()
        self._root_runs = root_runs
        self._root_executor = root_executor
        root_executor.observe_thread_branch = self._thread_links.observe_branch
        self._sides = SideSessionManager()
        self._delete_stop_seconds = _DELETE_STOP_SECONDS
        self._tool_executions = tool_executions
        tool_executions.deliver = self._deliver_tool_completion
        tool_executions.deliver_subagent = self._deliver_subagent_input
        tool_executions.runtime.reports_background_completions = True
        tool_executions.changed = self._tool_execution_changed
        if host == "acp_stdio":
            tool_executions.prompt_only = self._completion_waits_for_acp_prompt
            tool_executions.prompt_ready = self._publish_acp_background_ready
        self._subagent_operator = subagent_operator
        self._live_hub = live_hub
        self._summary_hub = summary_hub
        self._copilot_account = copilot_account
        self._copilot_login = copilot_login
        self.subscription_accounts = SubscriptionAccounts(store.layout.root)
        self.subscription_usage = SubscriptionUsage(self.subscription_accounts, model_providers=catalog.model_providers)
        self._codex_account = codex_account
        self._chatgpt_account = chatgpt_account
        self._codex_account_error = codex_account_error
        self._rediscover_accounts = rediscover_accounts
        self._resolve_sandbox_executable = resolve_sandbox_executable
        self._envd = envd
        self.computer = ComputerService(
            store,
            threads,
            envd,
            self._api_keys,
            self._configurations.current,
            configuration_path.expanduser().resolve().parent if configuration_path is not None else None,
            compaction=self._compaction,
            resolver=self._utility_resolver,
        )
        self._devices = devices
        self._environment_monitoring = environment_monitoring
        self._device_pairings = DevicePairings()
        self._configuration_lock = Lock()
        self._sandbox_ready_paths: set[Path] = set()
        self._grok_account = grok_account
        self._grok_account_error = grok_account_error
        self._codex_login = codex_login
        self._grok_login = grok_login
        self._candidate_error = candidate_error
        self._applied_configuration: LoadedHarnessUiConfiguration | None = None
        self._configuration_seen = configuration_path is not None and configuration_path.exists()
        self._configuration_fingerprint: tuple[tuple[str, tuple[int, int, int, int]], ...] | None = None
        self._state = AppState.starting
        self._operation_lock = Lock()
        self._dictation_lookups: TaskGroup | None = None
        self._dictation_lookup_slots = CapacityLimiter(2)
        self._operation_scopes: set[CancelScope] = set()
        self._operations_idle = Event()
        self._operations_idle.set()

    def connectors(self) -> Connectors:
        if self._connectors is None:
            raise HarnessUiError("Connectors are available only in WebUI.", code="connector_runtime_unavailable")
        return self._connectors

    async def configure_connector(
        self, configuration: ConnectorConfiguration, *, expected_version: int | None
    ) -> Instance:
        async with self._operation():
            await self.connectors().save(configuration, expected_version=expected_version)
            return await self.connectors().instance(configuration.connector_id)

    async def begin_connector_setup(self, connector_id: str, *, intent: str = "configure") -> SetupSnapshot:
        async with self._operation():
            return await self.connectors().begin_setup(connector_id, intent=intent)

    async def act_connector_setup(self, session_id: str, command: SetupCommand) -> SetupSnapshot:
        async with self._operation():
            return await self.connectors().act(session_id, command)

    async def delete_connector(self, connector_id: str, *, expected_version: int) -> None:
        async with self._operation():
            await self.connectors().delete(connector_id, expected_version=expected_version)

    def thread_tools(self) -> ThreadToolController:
        self._require_ready()
        if self._thread_tools is None:
            raise HarnessUiError("Thread tools are available only in WebUI.", code="thread_tools_unavailable")
        return self._thread_tools

    def schedules(self) -> ScheduleController:
        self._require_ready()
        if self._schedules is None:
            raise AppStateError("Schedules require WebUI mode.", code="schedule_unavailable")
        return self._schedules

    def bot(self) -> BotController:
        if self._bot is None:
            raise HarnessUiError("Bot is available only in WebUI.", code="bot_unavailable")
        return self._bot

    def inbox(self) -> InboxController:
        if self._inbox is None:
            raise HarnessUiError("Inbox is available only in WebUI.", code="inbox_unavailable")
        return self._inbox

    async def _inbox_auto_mark_read(self) -> bool:
        configuration = await self._configurations.current()
        return configuration is None or configuration.document.inbox.auto_mark_read

    def voice(self) -> VoiceController:
        if self._voice is None:
            raise HarnessUiError("Live is available in WebUI with a configuration directory.", code="live_unavailable")
        return self._voice

    async def transcribe(self, request: DictationInput) -> DictationResult:
        async with self._operation():
            source = await self._configurations.current()
            if source is None:
                raise HarnessUiError("Select a dictation source in settings.", code="dictation_unconfigured")
            reference = None
            if source.document.dictation.context_words:
                reference = partial(self._dictation_reference, request, source)
            elif request.focus_names:
                request = request.model_copy(update={"focus_names": []})
            if source.document.dictation.backend == "codex":
                return await self._transcribe_subscription(request, source, reference=reference)
            if not (model_id := source.document.dictation.model):
                raise HarnessUiError("Select a dictation source in settings.", code="dictation_unconfigured")
            model, recipe = await self._utility_model(source, model_id, request.thread_id or "dictation")
            return DictationResult(text=await transcribe_audio(request, model, recipe.settings, reference=reference))

    async def transcribe_dictation_chunk(self, request: DictationChunkInput) -> DictationChunkResult:
        async with self._operation():
            source = await self._codex_dictation_source()
            group = self._dictation_group(source)
            try:
                text = await recognize_subscription(
                    decode_audio(request),
                    group,
                    self.subscription_accounts,
                    self.subscription_usage,
                    source.document.dictation.codex.model,
                    configuration=source.document.run_configuration,
                )
            except ModelResolutionError as error:
                raise HarnessUiError(str(error), code=error.code) from None
            return DictationChunkResult(text=text)

    async def finalize_dictation(self, request: DictationFinalizeInput) -> DictationResult:
        async with self._operation():
            source = await self._codex_dictation_source()
            transcript = request.transcript.strip()
            if not transcript:
                return DictationResult(text="")
            group = self._dictation_group(source)
            workspace = ""
            if source.document.dictation.context_words:
                workspace = await self._dictation_reference(request, source)
            elif request.focus_names:
                request = request.model_copy(update={"focus_names": []})
            return await polish_subscription(
                request,
                transcript,
                group,
                self.subscription_accounts,
                self.subscription_usage,
                source.document.dictation.codex.model,
                configuration=source.document.run_configuration,
                workspace=workspace,
            )

    async def _codex_dictation_source(self) -> LoadedHarnessUiConfiguration:
        source = await self._configurations.current()
        if source is None or source.document.dictation.backend != "codex":
            raise HarnessUiError("Select Codex subscription in Dictation settings.", code="dictation_unconfigured")
        return source

    async def _dictation_reference(self, request: DictationContext, source: LoadedHarnessUiConfiguration) -> str:
        global_guidance = _global_guidance(source)
        project = root = project_guidance = ""
        roots: tuple[str, ...] = ()
        directories: list[str] = []
        try:
            # A single budget covers the optional scope lookup and the local filesystem.
            with move_on_after(_DICTATION_REFERENCE_SECONDS):
                default_environment = None
                bindings = ()
                if request.thread_id is not None:
                    thread = await self._dictation_thread(request.thread_id)
                    if thread is not None:
                        configuration = await self._threads.effective_configuration(thread, generation=source)
                        selected_project = source.projects.get(configuration.project_id or "")
                        project = selected_project.name if selected_project else ""
                        roots = configuration.local_roots
                        default_environment = configuration.default_environment
                        bindings = configuration.environment_bindings
                elif selected_project := source.projects.get(request.project_id or ""):
                    project = selected_project.name
                    roots = tuple(item.path for item in selected_project.roots)
                    default_environment = selected_project.defaults.default_environment
                    bindings = selected_project.defaults.environment_bindings or ()
                if selected_root := default_local_root(
                    roots, default_environment, reserved=(binding.alias for binding in bindings)
                ):
                    path = Path(selected_root)
                    root = path.name
                    if self._host_files.enabled:
                        directories, project_guidance = await local_workspace_reference(path)
        except Exception:
            # Optional reference must not replace useful ASR or prevent transcription.
            pass
        try:
            home = (str(Path.home()),)
        except RuntimeError:
            home = ()
        return workspace_reference_json(
            project=project,
            root=root,
            directories=directories,
            project_guidance=project_guidance,
            global_guidance=global_guidance,
            host_paths=(*roots, *((str(self._configuration_path.parent),) if self._configuration_path else ()), *home),
        )

    async def _dictation_thread(self, thread_id: str) -> Thread | None:
        # Admitted SQLite work shields cancellation to return its connection safely.
        # Let the request stop waiting while that work finishes under App ownership.
        tasks = self._dictation_lookups
        if tasks is None:
            return None
        scope = CancelScope()
        try:
            self._dictation_lookup_slots.acquire_on_behalf_of_nowait(scope)
        except WouldBlock:
            return None
        ready = Event()
        thread: Thread | None = None

        async def lookup() -> None:
            nonlocal thread
            try:
                with scope:
                    thread = await self._store.threads.get(thread_id)
            except Exception:
                pass  # Missing optional scope must not affect dictation.
            finally:
                self._dictation_lookup_slots.release_on_behalf_of(scope)
                ready.set()

        try:
            tasks.start_soon(lookup)
        except RuntimeError:
            self._dictation_lookup_slots.release_on_behalf_of(scope)
            return None
        try:
            await ready.wait()
            return thread
        finally:
            scope.cancel()

    def _prediction_blocked_by_workers(self, thread_id: str, continuation_id: str) -> bool:
        return self._root_runs.is_waiting_goal(
            thread_id, continuation_id
        ) or self._root_runs.has_active_or_settling_workers(thread_id)

    async def _prediction_eligible(
        self, thread_id: str, continuation_id: str, execution_id: str, kind: PredictionSource
    ) -> bool:
        source = await self._configurations.current()
        if source is None or not source.document.input_prediction.enabled:
            return False
        row = await self._store.threads.get_with_roles(thread_id)
        if row is None:
            return False
        thread, owner, _, _ = row
        return (
            thread.configuration.agent_source.kind == kind
            and thread_supports_prediction(
                source.document.input_prediction, thread, kind=kind, worker=owner is not None
            )
            and thread.last_execution is not None
            and thread.last_execution.status == "completed"
            and thread.last_execution.execution_id == execution_id
            and (thread.read_model is None or thread.read_model.deferred_requests is None)
            and thread.continuation is not None
            and thread.continuation.logical_digest == continuation_id
            and await self._root_runs.active(thread_id) is None
            and not self._prediction_blocked_by_workers(thread_id, continuation_id)
            and (self._thread_tools is None or not await self._thread_tools.has_pending_followups(thread_id))
        )

    async def _predict_acp_input(self, context: PluginPostRunContext) -> str | None:
        source = await self._configurations.current()
        if source is None or not source.document.input_prediction.acp_enabled:
            return None
        model_id = source.document.input_prediction.model
        assert model_id is not None
        row = await self._store.threads.get_with_roles(context.thread_id)
        if row is None:
            return None
        thread, owner, coordinator, _ = row
        configuration = await self._threads.effective_configuration(thread, generation=source)
        project_id = configuration.project_id
        project = source.projects.get(project_id or "")
        role: ThreadRole = "worker" if owner else "coordinator" if coordinator else "ordinary"
        sender_roles: dict[str, str] = {}
        if owner:
            sender_roles[owner] = "Coordinator"
        elif coordinator:
            sender_roles = dict.fromkeys(await self._store.threads.coordinator_worker_ids(thread.thread_id), "Worker")
        continuation_id = thread.continuation.logical_digest if thread.continuation else None
        if continuation_id is None or context.metadata.get("continuation_id") != continuation_id:
            return None
        quiet = context.metadata.get("quiet_completion") is True
        async with self._projections.prediction_entries(
            thread, continuation_id=continuation_id, quiet=quiet
        ) as entries:
            conversation = await conversation_reference(*entries, sender_roles=sender_roles, quiet_completion=quiet)
        if not conversation.text:
            return None
        work = await self._work.snapshot(thread.thread_id, ("tasks",))
        memory = ""
        if self._configuration_path is not None and source.document.memory.enabled:
            memory = await memory_reference(self._configuration_path.parent, project_id)
        reference = prediction_reference(
            conversation=conversation,
            thread=thread_reference(
                thread.title,
                project.name if project else "",
                role,
                work,
            ),
            guidance=_global_guidance(source) if not conversation.has_user_text else "",
            memory=memory,
        )
        recipe = AgentCompositionResolver(self._catalog).model_recipe(source.models[model_id], source)
        cache_settings = apply_prompt_cache_defaults(recipe.route, {}, source.document.auto_prompt_cache)
        recipe = recipe.model_copy(
            update={
                "settings": cache_settings,
                "thinking_override": None,
                "automatic_cache_keys": tuple(cache_settings),
                "model_characteristics": None,
            }
        )
        key = model_recipe_id(recipe)
        resolver = HarnessUiModelResolver(
            {key: recipe},
            api_keys=self._api_keys,
            subscription_sources=self._subscription_sources,
            configuration=source.document.run_configuration,
        )
        affinity_scope = f"input-prediction:{project_id or 'global'}"
        model = await resolver.resolve(key, thread_id=affinity_scope, prediction="standalone", notify_selection=False)
        cost = await to_thread.run_sync(resolver.pricing, None)
        if isinstance(reporter := context.usage_reporter, ThreadUsageReporter):
            context = replace(
                context, usage_reporter=replace(reporter, configured={**reporter.configured, key: recipe})
            )
        if self._prediction_blocked_by_workers(thread.thread_id, continuation_id):
            return None
        openai_route = recipe.route.partition(":")[0] in {"openai", "openai-responses", "openai-chat"}
        return await predict_standalone(
            context,
            model,
            key,
            cost,
            reference,
            cache_settings,
            openai_affinity_scope=affinity_scope if openai_route else None,
        )

    async def _publish_input_prediction(
        self,
        thread_id: str,
        continuation_id: str,
        execution_id: str,
        text: str | None,
        kind: PredictionSource,
        *,
        previous_continuation_id: str | None = None,
    ) -> bool:
        async with self._root_runs.require_inactive(thread_id, clear_interaction=False):
            if not await self._prediction_eligible(thread_id, continuation_id, execution_id, kind):
                return False
            async with self._shared_drafts_lock:
                draft = await self._load_shared_draft(thread_id)
                if text is None:
                    cached = draft.prediction
                    if cached is None or cached.continuation_id != previous_continuation_id:
                        return False
                    text = cached.text
                await draft.set_prediction(
                    CachedInputPrediction(continuation_id=continuation_id, text=text),
                    admit=lambda: not self._prediction_blocked_by_workers(thread_id, continuation_id),
                )
                return True

    async def _utility_model(
        self,
        source: LoadedHarnessUiConfiguration,
        model_id: str,
        thread_id: str,
        *,
        configuration: RunConfiguration | None = None,
    ) -> tuple[Model, ResolvedModelRecipe]:
        resolver, key, recipe = self._utility_resolver(source, model_id, configuration=configuration)
        return await resolver.resolve(key, thread_id=thread_id), recipe

    def _utility_resolver(
        self,
        source: LoadedHarnessUiConfiguration,
        model_id: str,
        *,
        configuration: RunConfiguration | None = None,
    ) -> tuple[HarnessUiModelResolver, str, ResolvedModelRecipe]:
        recipe = AgentCompositionResolver(self._catalog).model_recipe(source.models[model_id], source)
        key = model_recipe_id(recipe)
        resolver = HarnessUiModelResolver(
            {key: recipe},
            api_keys=self._api_keys,
            subscription_sources=self._subscription_sources,
            configuration=configuration or source.document.run_configuration,
        )
        return resolver, key, recipe

    async def suggest_chat_title(self, thread_id: str, *, model_id: str | None = None) -> str:
        async with self._operation():
            read_attachment = partial(self._thread_files.read, thread_id)
            messages = [
                await title_message_from_entry(entry, read_attachment)
                for entry in await self._projections.title_entries(thread_id)
            ]
            source = await self._configurations.current()
            if source is None:
                raise AppStateError("No accepted configuration is selected.", code="configuration_not_accepted")
            model_id = source.document.chat_title_model or model_id
            if not model_id:
                config = await self.inspect_thread_configuration(thread_id)
                model_id = config.next_model_id
            if not model_id or model_id not in source.models:
                raise ThreadError("Select a chat title model in Settings.", code="chat_title_model_unavailable")
            thread = await self._threads.get(thread_id)
            selected = thread.configuration.agent_source
            agent_id = (
                selected.id if selected.kind == "agent" else source.bot_agent_id if selected.kind == "bot" else None
            )
            if selected.kind == "app" and (options := source.document.app_plugins.apps.get(selected.id)) is not None:
                agent_id = options.agent
            configuration = run_configuration_for(
                source, agent_id=agent_id, override=thread.configuration.private_network_access
            )
            return await self._generate_chat_title(thread_id, messages, source, model_id, configuration=configuration)

    async def _generate_chat_title(
        self,
        thread_id: str,
        messages: list[TitleMessage],
        source: LoadedHarnessUiConfiguration,
        model_id: str,
        *,
        configuration: RunConfiguration,
    ) -> str:
        try:
            model, recipe = await self._utility_model(source, model_id, thread_id, configuration=configuration)
        except ModelResolutionError as exc:
            raise HarnessUiError(str(exc), code=exc.code) from None
        global_guidance = _global_guidance(source)
        return await generate_title(
            messages,
            model,
            recipe,
            configuration=configuration,
            read_attachment=partial(self._thread_files.read, thread_id),
            global_guidance=global_guidance,
            custom_instructions=source.document.chat_title_instructions,
        )

    async def _title_new_chat(self, admission: RootRunAdmission) -> None:
        if not admission.source.document.auto_chat_title:
            return
        thread = admission.thread
        if thread.thread_id == BOT_THREAD_ID or thread.title or thread.continuation or thread.last_execution:
            return
        prompt = admission.prompt
        if prompt is None:
            return
        message = title_message_from_prompt(prompt)
        if not message.has_input:
            return
        model = admission.published.value.root.model
        title_model_id = admission.source.document.chat_title_model or (model.model_id if model is not None else None)
        if title_model_id is None:
            return
        async with self._operation():
            try:
                title = await self._generate_chat_title(
                    thread.thread_id,
                    [message],
                    admission.source,
                    title_model_id,
                    configuration=admission.published.value.run_configuration,
                )
            except HarnessUiError as exc:
                get_logger(__name__).info(
                    "Automatic chat title unavailable", extra={"thread_id": thread.thread_id, "code": exc.code}
                )
                return
            try:
                await self.update_thread_metadata(
                    thread_id=thread.thread_id,
                    mutation=ThreadMetadataMutation(
                        expected_version=thread.metadata_version,
                        patch=ThreadMetadataPatch(title=title),
                    ),
                )
            except HarnessUiError as exc:
                # A later edit or deletion wins over the first submission's automatic title.
                if exc.code not in {"thread_metadata_conflict", "thread_missing"}:
                    raise

    def _dictation_group(self, source: LoadedHarnessUiConfiguration) -> SubscriptionGroupResource:
        options = source.document.dictation.codex
        group = source.subscription_groups.get(options.group or "codex-default")
        if options.account:
            group = SubscriptionGroupResource(
                schema_version="1",
                kind="subscription_group",
                id="dictation-account",
                name="Dictation account",
                provider="codex",
                accounts=(SubscriptionGroupMember(account=options.account),),
            )
        if group is None or group.provider != "codex":
            raise HarnessUiError(
                "Select a Codex account or subscription group in Dictation settings.", code="dictation_unconfigured"
            )
        configuration = source.document.run_configuration
        if configuration.allowed_hosts is not None:
            raise HarnessUiError(
                "Codex subscription Models cannot enforce Run allowed hosts.", code="model_configuration_unsupported"
            )
        return group

    async def _transcribe_subscription(
        self,
        request: DictationInput,
        source: LoadedHarnessUiConfiguration,
        *,
        reference: DictationReference | None,
    ) -> DictationResult:
        group = self._dictation_group(source)
        try:
            return await transcribe_subscription(
                request,
                group,
                self.subscription_accounts,
                self.subscription_usage,
                source.document.dictation.codex.model,
                configuration=source.document.run_configuration,
                reference=reference,
            )
        except ModelResolutionError as error:
            raise HarnessUiError(str(error), code=error.code) from None

    async def _voice_model(self, source: LoadedHarnessUiConfiguration) -> tuple[CodexLiveModel, str]:
        from a13n_harness_ui.model_accounts.routing import account_order, choose_account

        assert source.document.live is not None and source.document.live.model is not None
        voice = source.document.live.voice
        if voice == "marin" or voice == "cedar":
            raise ThreadError(
                "Choose cove or another Codex V3 voice in Live settings before starting voice.",
                code="live_voice_incompatible",
            )
        recipe = AgentCompositionResolver(self._catalog).model_recipe(source.models[source.document.live.model], source)
        group = recipe.subscription_group
        assert group is not None
        account = await choose_account(
            group,
            self.subscription_accounts,
            self.subscription_usage,
            recipe.route.partition(":")[2],
            account_order(group),
        )
        store = self.subscription_accounts.store(account)
        assert isinstance(store, CodexAccountStore)
        return (
            CodexLiveModel(
                BoundCodexCredentialSource(store, account_id=account.upstream_account_id),
                voice=voice,
                configuration=source.document.run_configuration,
            ),
            account.id,
        )

    def _push(self) -> WebPush:
        if self._web_push is None:
            raise HarnessUiError("Web Push is only available in WebUI mode.", code="push_unavailable")
        return self._web_push

    async def push_configuration(self) -> PushConfiguration:
        async with self._operation():
            return await self._push().configuration()

    async def subscribe_push(self, subscription: PushSubscriptionInput) -> PushSubscriptionView:
        async with self._operation():
            return PushSubscriptionView(subscription_id=await self._push().repository.save(subscription))

    async def record_push_activity(self, subscription_id: str) -> None:
        async with self._operation():
            if not await self._push().repository.mark_active(subscription_id):
                raise HarnessUiError("Push subscription not found.", code="not_found")

    async def unsubscribe_push(self, subscription_id: str) -> None:
        async with self._operation():
            await self._push().repository.remove(subscription_id)

    async def test_push(self, subscription_id: str) -> PushTestResult:
        async with self._operation():
            return await self._push().test(subscription_id)

    async def start_login(self, request: LoginRequest) -> LoginStatus:
        async with self._operation():
            if self._logins is None:
                raise AppStateError("Interactive login is unavailable.", code="login_unavailable")
            registration = self._catalog.model_providers.get(request.provider)
            if registration is not None:
                account_id = request.account_id
                account = (
                    await self.subscription_accounts.ensure_default(
                        request.provider, registration.declaration.display_name
                    )
                    if account_id is None or account_id == f"acct-{request.provider}-default"
                    else await self.subscription_accounts.get(account_id, available=True)
                )
                store = self.subscription_accounts.store(account)
                if account.provider != request.provider or not isinstance(store, PluginAccountStore):
                    raise AppStateError("The provider does not match this account.", code="account_provider_mismatch")
                return self._logins.start(
                    request.model_copy(update={"account_id": account.id}), account=store, plugin=(registration, account)
                )
            if request.provider in {"codex", "grok"}:
                account_id = request.account_id or f"acct-{request.provider}-default"
                account = await self.subscription_accounts.get(account_id)
                if account.provider != request.provider:
                    raise AppStateError(
                        "The subscription provider does not match this account.", code="account_provider_mismatch"
                    )
                return self._logins.start(
                    request.model_copy(update={"account_id": account_id}),
                    account=self.subscription_accounts.store(account),
                )
            self._builtin_account_provider(request.provider)
            if request.account_id is not None:
                raise AppStateError("This provider does not use subscription groups.", code="account_provider_mismatch")
            return self._logins.start(request)

    async def active_login(self) -> LoginStatus | None:
        async with self._operation():
            return self._logins.active() if self._logins is not None else None

    async def login_status(self, session_id: str) -> LoginStatus:
        async with self._operation():
            if self._logins is None:
                raise AppStateError("Interactive login is unavailable.", code="login_unavailable")
            return self._logins.status(session_id)

    async def submit_login_callback(self, session_id: str, callback_url: str) -> LoginStatus:
        async with self._operation():
            if self._logins is None:
                raise AppStateError("Interactive login is unavailable.", code="login_unavailable")
            return self._logins.submit_callback(session_id, callback_url)

    async def cancel_login(self, session_id: str) -> LoginStatus:
        async with self._operation():
            if self._logins is None:
                raise AppStateError("Interactive login is unavailable.", code="login_unavailable")
            return await self._logins.cancel(session_id)

    async def list_api_keys(self) -> tuple[ApiKeyStatus, ...]:
        async with self._operation():
            return await self._api_keys.list()

    async def put_api_key(self, value: ApiKeyInput) -> ApiKeyStatus:
        async with self._operation():
            result = await self._api_keys.put(value)
            await self._devices.browser_credential_changed(value.credential_ref, value.key.get_secret_value())
            return result

    async def delete_api_key(self, reference: str) -> None:
        async with self._operation():
            await self._api_keys.delete(reference)
            await self._devices.browser_credential_changed(reference, None)

    @property
    def data_root(self) -> Path:
        return self._settings.storage.data_root

    @property
    def configuration_root(self) -> Path | None:
        path = self._configuration_path
        return path.expanduser().resolve().parent if path is not None else None

    @property
    def state(self) -> AppState:
        return self._state

    async def status(self) -> AppStatus:
        async with self._operation():
            current_digest = await self._store.configurations.current_digest()
            configuration = await self._configurations.current()
            prediction = configuration.document.input_prediction if configuration is not None else None
            return AppStatus(
                content_plugin_diagnostics=(() if configuration is None else configuration.content_plugin_diagnostics),
                capability_warnings=self._configurations.capability_warnings,
                app_plugin_diagnostics=self.app_plugins.diagnostics,
                memory_organization=self._memory_organizer.status(configuration),
                input_prediction_enabled=prediction is not None and prediction.enabled,
                input_prediction_acp_enabled=prediction is not None and prediction.acp_enabled,
                input_prediction_include_workers=prediction is not None and prediction.workers_enabled,
                send_shortcut=configuration.document.webui.send_shortcut if configuration is not None else "enter",
                shortcuts=(
                    configuration.document.webui.shortcuts
                    if configuration is not None
                    else WebUiShortcutsConfiguration()
                ),
                coordinator_by_default=configuration is not None
                and configuration.document.webui.coordinator_by_default,
                inbox_auto_mark_read=configuration is None or configuration.document.inbox.auto_mark_read,
                state=self._state,
                object_count=await self._store.object_count(),
                accepted_generation_digest=current_digest,
                candidate_error_code=(None if self._candidate_error is None else self._candidate_error.code),
                candidate_error_message=(None if self._candidate_error is None else str(self._candidate_error)),
            )

    async def runtime_diagnostics(self, gc_tracker: GcTracker) -> RuntimeDiagnostics:
        async with self._operation():
            return await runtime_snapshot(
                gc_tracker,
                component_counts(
                    self._live_hub, self._root_runs, self._root_executor, self._sides, self._acp_sessions, self._devices
                ),
            )

    async def current_configuration(self) -> LoadedHarnessUiConfiguration | None:
        async with self._operation():
            return await self._configurations.current()

    async def reload_configuration(self) -> LoadedHarnessUiConfiguration | None:
        """Load and accept one stable complete source tree, retaining the previous generation on failure."""

        async with self._operation(), self._configuration_lock:
            await self._reload_configuration_from_path()
            return await self._configurations.current()

    async def _reload_configuration_from_path(self) -> None:
        path = self._require_configuration_path()
        if not path.exists():
            if not self._configuration_seen:
                return
            diagnostic_changed = self._replace_candidate_error(
                ConfigurationError(
                    "The Harness UI configuration root is unavailable.",
                    code="settings_unavailable",
                    details={"path": str(path)},
                )
            )
            if diagnostic_changed:
                await self._summary_hub.publish(kind="configuration")
            return
        self._configuration_seen = True
        generation_changed = False
        try:
            candidate = await load_harness_ui_configuration(
                path,
                content_plugin_root=self._content_plugin_root,
            )
            published = await self.subscription_accounts.publish_default_groups(
                path.parent,
                candidate.subscription_group_providers(),
                existing_groups=frozenset(candidate.subscription_groups),
            )
            if published:
                candidate = await load_harness_ui_configuration(path, content_plugin_root=self._content_plugin_root)
            current = await self._store.configurations.current_digest()
            if candidate.source_digest != current:
                await self._configurations.accept(
                    candidate,
                    expected_current_digest=current,
                )
            generation_changed = await self._apply_configuration_generation(candidate)
            self._devices.update_monitoring_sources(candidate.devices.values())
            await self._devices.synchronize_registrations(candidate.devices.values())
            candidate_error: HarnessUiError | None = None
        except HarnessUiError as exc:
            candidate_error = exc
        diagnostic_changed = self._replace_candidate_error(candidate_error)
        if generation_changed or diagnostic_changed:
            await self._summary_hub.publish(kind="configuration")
        if generation_changed:
            await self._summary_hub.publish(kind="project")

    async def _observe_configuration(self) -> None:
        while self._state is AppState.ready:
            await sleep(0.5)
            if self._state is not AppState.ready:
                return
            await self._devices.observe_browser_credentials()
            path = self._require_configuration_path()
            if not self._configuration_seen and not path.exists():
                continue
            # Fast unlocked fingerprint check avoids acquiring _configuration_lock
            # or touching SQLite on idle ticks when files have not changed.
            try:
                observed = await configuration_tree_fingerprint(
                    path,
                    content_plugin_root=self._content_plugin_root,
                )
            except HarnessUiError:
                observed = None
            if observed is not None and observed == self._configuration_fingerprint:
                continue
            # App-owned publication and acceptance share one critical section.
            # External editors remain last-write-wins; this only avoids racing
            # our own SQLite head selection or observing our partial setup writes.
            async with self._configuration_lock:
                path = self._require_configuration_path()
                if not self._configuration_seen and not path.exists():
                    continue
                try:
                    fingerprint = await configuration_tree_fingerprint(
                        path,
                        content_plugin_root=self._content_plugin_root,
                    )
                except HarnessUiError as exc:
                    diagnostic_changed = self._replace_candidate_error(exc)
                    self._configuration_fingerprint = None
                    if diagnostic_changed:
                        await self._summary_hub.publish(kind="configuration")
                    continue
                if fingerprint == self._configuration_fingerprint:
                    continue
                self._configuration_fingerprint = fingerprint
                await self._reload_configuration_from_path()

    async def mcp_connection(self, server_id: str) -> McpConnection:
        async with self._operation():
            return await to_thread.run_sync(
                connection_settings, self._require_configuration_path(), await self._configurations.current(), server_id
            )

    async def mcp_tool_settings(self, server_id: str) -> McpToolSettings:
        async with self._operation():
            return await to_thread.run_sync(
                tool_settings, self._require_configuration_path(), await self._configurations.current(), server_id
            )

    async def discover_mcp_tools(self, server_id: str) -> tuple[McpToolDescriptor, ...]:
        async with self._operation():
            source = await self._configurations.current()
            return await discover_tools(
                source, server_id, self._require_configuration_path().parent, oauth=self._mcp_oauth
            )

    async def update_mcp_server(
        self, server_id: str, request: McpToolSelection | McpConnectionUpdate
    ) -> ConfigurationMutationResult:
        async with self._operation(), self._configuration_lock:
            source = await self._configurations.current()
            path = self._require_configuration_path()
            if isinstance(request, McpToolSelection):
                relative_path, mutation = await to_thread.run_sync(selection_mutation, path, source, server_id, request)
            else:
                relative_path, mutation = await to_thread.run_sync(
                    connection_mutation, path, source, server_id, request
                )
            result = await mutate_configuration_source(
                path,
                relative_path,
                mutation,
                validate_candidate=self._configurations.validate,
                content_plugin_root=self._content_plugin_root,
            )
            return await self._accept_mutation(result)

    async def configuration_sources(self) -> ConfigurationSourceCatalog:
        """List the accepted generation, not a live filesystem or credential inventory."""
        async with self._operation():
            return source_catalog(await self._configurations.current(), self._require_configuration_path())

    async def configuration_source(self, *, relative_path: str) -> ConfigurationSourceView:
        async with self._operation():
            return source_view(await self._configurations.current(), self._require_configuration_path(), relative_path)

    def _validate_configuration_edit(self, candidate: LoadedHarnessUiConfiguration, *, relative_path: str) -> None:
        self._configurations.validate(candidate)
        if relative_path == self._require_configuration_path().name:
            self.computer.validate_configuration(candidate.document.webui.computer)

    async def validate_configuration(
        self, *, relative_path: str, request: ResourceMutationRequest
    ) -> ConfigurationValidation:
        async with self._operation(), self._configuration_lock:
            candidate = await validate_configuration_source(
                self._require_configuration_path(),
                relative_path,
                request,
                validate_candidate=partial(self._validate_configuration_edit, relative_path=relative_path),
                content_plugin_root=self._content_plugin_root,
            )
            return ConfigurationValidation(candidate_digest=candidate.source_digest)

    async def mutate_configuration(
        self,
        *,
        relative_path: str,
        request: ResourceMutationRequest,
    ) -> ConfigurationMutationResult:
        async with self._operation(), self._configuration_lock:
            path = self._require_configuration_path()
            result = await mutate_configuration_source(
                path,
                relative_path,
                request,
                validate_candidate=partial(self._validate_configuration_edit, relative_path=relative_path),
                content_plugin_root=self._content_plugin_root,
            )
            return await self._accept_mutation(result)

    async def delete_configuration(
        self,
        *,
        relative_path: str,
    ) -> ConfigurationMutationResult:
        async with self._operation(), self._configuration_lock:
            path = self._require_configuration_path()
            result = await delete_configuration_source(
                path,
                relative_path,
                validate_candidate=self._configurations.validate,
                content_plugin_root=self._content_plugin_root,
            )
            return await self._accept_mutation(result)

    async def preview_subagent_import(
        self,
        *,
        product: ExternalSubagentProduct | str,
        scope: ExternalSubagentScope | str,
        inherit_runtime: bool = False,
        project_root: Path | None = None,
        user_home: Path | None = None,
    ) -> ExternalSubagentImportPreview:
        async with self._operation():
            return await preview_external_subagent_import(
                self._require_configuration_path(),
                product=product,
                inherit_runtime=inherit_runtime,
                scope=scope,
                project_root=project_root,
                user_home=user_home,
                content_plugin_root=self._content_plugin_root,
            )

    async def apply_subagent_import(
        self,
        candidate: ExternalSubagentImportCandidate,
    ) -> ConfigurationMutationResult:
        async with self._operation(), self._configuration_lock:
            result = await apply_external_subagent_import(
                self._require_configuration_path(),
                candidate,
                validate_candidate=self._configurations.validate,
                content_plugin_root=self._content_plugin_root,
            )
            return await self._accept_mutation(result)

    async def web_provider_catalog(self) -> WebProviderCatalogView:
        async with self._operation():
            source = await self._configurations.current()
            return describe_web_providers(() if source is None else source.web_providers.values())

    async def list_catalog(self) -> tuple[CatalogReference, ...]:
        async with self._operation():
            return self._catalog.references

    async def refresh_catalog(self) -> tuple[CatalogReference, ...]:
        async with self._operation():
            references = self._catalog.refresh()
            await self._summary_hub.publish(kind="catalog")
            return references

    async def projects(self) -> tuple[ProjectSummary, ...]:
        async with self._operation():
            return await self._projections.projects()

    async def environment_profiles(self) -> tuple[EnvironmentProfileSummary, ...]:
        """Return release-owned modes plus accepted custom Environment profiles."""

        async with self._operation():
            source = await self._configurations.current()
            if source is None:
                raise ConfigurationError(
                    "No accepted Harness UI configuration is selected.",
                    code="configuration_not_accepted",
                )
            result = [
                EnvironmentProfileSummary(
                    profile_id=profile.profile_id,
                    name=profile.name,
                    mode=profile.mode.value,
                    description=profile.description,
                    provider_key=profile.provider_key,
                    release_owned=True,
                    canonical_host_paths=self._catalog.environment_adapter(
                        profile.adapter_key,
                        profile.provider_key,
                    ).preserves_host_paths,
                )
                for profile in BUILT_IN_ENVIRONMENT_PROFILES
            ]
            for profile in sorted(
                source.environment_profiles.values(), key=lambda item: (item.name.casefold(), item.id)
            ):
                adapter = self._catalog.environment_adapter(profile.adapter_key, profile.provider_key)
                result.append(
                    EnvironmentProfileSummary(
                        profile_id=profile.id,
                        name=profile.name,
                        mode="custom",
                        description=f"Custom Environment profile using {profile.provider_key}.",
                        provider_key=profile.provider_key,
                        release_owned=False,
                        canonical_host_paths=adapter.preserves_host_paths,
                    )
                )
            return tuple(result)

    async def cwd_project_ids(self, directory: Path) -> tuple[str, ...]:
        """Read Projects whose default root is this exact invocation directory."""
        normalized = await to_thread.run_sync(lambda: directory.resolve(strict=True))
        source = await self.current_configuration()
        return () if source is None else _cwd_project_ids(source, str(normalized))

    async def cwd_model_preference(
        self, directory: Path, *, project_id: str | None = None
    ) -> tuple[str, str | None] | None:
        """Read the launch Project's Model preference without creating resources.

        A resumed Project disambiguates exact-root matches. An unmatched directory
        uses the same prospective identity as first submission. Ambiguity has no
        implicit preference; a missing Model ID is returned for the UI to explain.
        """
        normalized = await to_thread.run_sync(lambda: directory.resolve(strict=True))
        async with self._operation():
            source = await self._configurations.current()
            if source is None:
                return None
            matches = _cwd_project_ids(source, str(normalized))
            if project_id not in matches:
                if len(matches) > 1:
                    return None
                project_id = matches[0] if matches else _new_cwd_project_id(str(normalized))
            assert project_id is not None
            return project_id, await self._store.project_models.get(project_id)

    async def remember_project_model(self, *, project_id: str, model_id: str | None) -> None:
        """Persist an explicit terminal choice; None clears it. No YAML is changed."""
        async with self._operation():
            source = await self._configurations.current()
            if source is None:
                raise AppStateError("Configure a model first.", code="configuration_unavailable")
            if model_id is not None and model_id not in source.models:
                raise AppStateError("The selected Model no longer exists.", code="model_missing")
            await self._store.project_models.set(project_id, model_id)

    async def create_project(self, *, project: ProjectResource) -> ProjectResource:
        """Create a configuration-backed Project without replacing an existing resource."""
        async with self._operation(), self._configuration_lock:
            path = self._require_configuration_path()
            source = await self._configurations.current()
            destination = f"projects/{project.id}.yaml"
            if (
                source is not None
                and (project.id in source.projects or any(item.relative_path == destination for item in source.sources))
            ) or await to_thread.run_sync((path.parent / destination).exists):
                raise AppStateError(
                    "Project already exists; inspect it before making changes.", code="project_conflict"
                )
            await to_thread.run_sync(_create_missing_project_roots, project)
            result = await mutate_configuration_source(
                path,
                destination,
                ResourceMutationRequest(content=project.model_dump_json()),
                validate_candidate=self._configurations.validate,
                content_plugin_root=self._content_plugin_root,
            )
            await self._accept_mutation(result)
            return result.configuration.projects[project.id]

    async def read_project_memory(self, *, project_id: str, path: str = "", offset: int = 0) -> dict[str, Any]:
        """Read one Project scope on demand; directory entries or bounded file text."""
        if offset < 0:
            raise ThreadError("Memory offset must be non-negative.", code="memory_offset_invalid")
        if not path:
            entries = await self.memory_files(project_id=project_id)
            end = min(len(entries), offset + 100)
            return {
                "project_id": project_id,
                "entries": [entry.model_dump(mode="json") for entry in entries[offset:end]],
                "next_offset": end if end < len(entries) else None,
            }
        value = await self.memory_file(project_id=project_id, path=path)
        end = min(len(value.text), offset + 16384)
        return {
            "project_id": project_id,
            "path": value.path,
            "version": value.version,
            "offset": offset,
            "text": value.text[offset:end],
            "next_offset": end if end < len(value.text) else None,
        }

    @staticmethod
    def cwd_session_configuration(
        source: LoadedHarnessUiConfiguration, directory: Path, defaults: RootThreadDefaults
    ) -> ResolvedThreadConfiguration | None:
        """Read creation defaults without allocating a Project or Thread."""
        project_id = _cwd_project_id(source, str(directory))
        try:
            return resolve_thread_configuration(source, replace(defaults, project_id=project_id))
        except ThreadError as exc:
            if exc.code != "thread_agent_missing" or defaults.agent_id is not None:
                raise
            return None

    async def ensure_cwd_project(self, directory: Path) -> str:
        """Select or create an ordinary Project without retargeting saved Threads.

        Resources remain internal configuration facts. The CLI invokes this on
        first submission or explicit resume, never merely to paint a landing prompt.
        """
        normalized = await to_thread.run_sync(lambda: directory.resolve(strict=True))
        if not normalized.is_dir():
            raise AppStateError("Project root must be a directory.", code="project_root_invalid")
        root = str(normalized)
        project_id = _new_cwd_project_id(root)
        source = await self.current_configuration()
        if source is None:
            raise AppStateError("Configure a model with /setup first.", code="configuration_unavailable")
        existing = _cwd_project_id(source, root)
        if existing is not None:
            return existing
        destination = f"projects/{project_id}.yaml"
        if project_id in source.projects or any(item.relative_path == destination for item in source.sources):
            raise AppStateError("Project identity conflicts with a configured resource.", code="project_conflict")
        await self.mutate_configuration(
            relative_path=destination,
            request=ResourceMutationRequest(
                content=json.dumps(
                    {
                        "schema_version": "1",
                        "kind": "project",
                        "id": project_id,
                        "name": normalized.name or root,
                        "roots": [{"path": root}],
                    }
                )
            ),
        )
        return project_id

    async def context_usage(self, thread_id: str) -> ContextUsageView:
        """Last reported root request footprint, not accumulated Run usage."""
        async with self._operation():
            acp_live = self._acp_sessions.live_context_window(thread_id)
            acp_peer = self._acp_sessions.live_peer_usage(thread_id)
            active = await self._root_runs.active(thread_id)
            if active is None:
                return await self._projections.context_usage(
                    thread_id, acp_live_context=acp_live, acp_live_peer=acp_peer
                )
            reference = await self._root_runs.composition_reference(active.receipt.receipt_id)
            if reference is None:
                return await self._projections.context_usage(
                    thread_id, acp_live_context=acp_live, acp_live_peer=acp_peer
                )
            composition = await self._store.objects.read_model(reference, ResolvedRunComposition)
            return await self._projections.context_usage(
                thread_id,
                active_composition=composition,
                active_run_id=active.run_id,
                acp_live_context=acp_live,
                acp_live_peer=acp_peer,
            )

    async def resolve_launch_project(
        self,
        directory: Path,
        *,
        project_id: str | None = None,
    ) -> LaunchProjectResolution:
        async with self._operation():
            return await self._terminal_projections.resolve_launch_project(
                directory,
                project_id=project_id,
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
        async with self._operation():
            return await self._terminal_projections.thread_activity(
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

    async def active_work_summary(self) -> ActiveWorkSummary:
        """Return authoritative process-local root and child activity counts."""

        async with self._operation():
            root_operations = await self._root_runs.active_count()
            child_executions = len(await self._subagent_operator.active_execution_ids())
            return ActiveWorkSummary(
                root_operations=root_operations,
                child_executions=child_executions,
            )

    async def usage_analytics(self, query: UsageQuery) -> UsageAnalyticsView:
        async with self._operation():
            source = await self._configurations.current()
            names = {item.id: item.name for item in source.projects.values()} if source is not None else {}
            return await self._store.usage_analytics.snapshot(query, project_names=names)

    async def thread_usage(self, *, thread_id: str) -> ThreadUsageView:
        async with self._operation():
            source = await self._configurations.current()
            models = (
                {item.id: (item.name, item.base_model or item.route) for item in source.models.values()}
                if source
                else {}
            )
            return await self._store.usage.snapshot(thread_id=thread_id, model_identities=models)

    async def thread_work(
        self,
        *,
        thread_id: str,
        include: tuple[Literal["tasks", "notes"], ...] = (),
    ) -> ThreadWork:
        async with self._operation():
            return await self._work.snapshot(thread_id, include)

    async def thread_notes(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
    ) -> NotePage:
        async with self._operation():
            return await self._terminal_projections.note_page(
                thread_id=thread_id,
                expected_continuation_id=expected_continuation_id,
            )

    async def thread_tasks(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        limit: int = 100,
    ) -> TaskPage:
        async with self._operation():
            return await self._terminal_projections.task_page(
                thread_id=thread_id,
                expected_continuation_id=expected_continuation_id,
                limit=limit,
            )

    async def thread_decisions(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
    ) -> DecisionBatchView | None:
        async with self._operation():
            return await self._terminal_projections.decisions(
                thread_id=thread_id,
                expected_continuation_id=expected_continuation_id,
            )

    async def extend_decisions(self, thread_id: str, continuation_id: str) -> DecisionDeadlineView:
        async with self._operation():
            if await self._store.threads.get(thread_id) is None:
                raise ThreadError("Thread does not exist.", code="thread_not_found")
            return await self._root_runs.extend_decisions(thread_id, continuation_id)

    async def thread_selectors(self) -> ThreadSelectorCatalog:
        environments = await self.environment_profiles()
        async with self._operation():
            return await self._terminal_projections.selectors(environments)

    async def complete_project_paths(
        self,
        *,
        project_id: str,
        query: str = "",
        limit: int = 50,
    ) -> ProjectPathCompletionPage:
        async with self._operation():
            return await self._terminal_projections.complete_project_paths(
                project_id=project_id,
                query=query,
                limit=limit,
            )

    async def skill_catalog(
        self,
        *,
        thread_id: str | None = None,
        defaults: NewThreadDefaults | None = None,
        environment: EnvironmentSelectionPatch | None = None,
        coordinator: bool = False,
        coordinator_thread_id: str | None = None,
    ) -> SkillCatalogView:
        async with self._operation():
            return await self._terminal_projections.skill_catalog(
                thread_id=thread_id,
                defaults=defaults,
                environment=environment,
                coordinator=coordinator,
                coordinator_thread_id=coordinator_thread_id,
            )

    async def validate_skill_references(
        self,
        references: tuple[SkillReference, ...],
        *,
        thread_id: str | None = None,
        defaults: NewThreadDefaults | None = None,
    ) -> tuple[str, ...]:
        async with self._operation():
            return await self._terminal_projections.validate_skill_references(
                references,
                thread_id=thread_id,
                defaults=defaults,
            )

    async def retained_review(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str,
        position: int,
        tool_call_id: str,
    ) -> ReviewView:
        async with self._operation():
            return await self._terminal_projections.retained_review(
                thread_id=thread_id,
                expected_continuation_id=expected_continuation_id,
                position=position,
                tool_call_id=tool_call_id,
            )

    async def deferred_review(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str,
        request_id: str,
    ) -> ReviewView:
        async with self._operation():
            return await self._terminal_projections.deferred_review(
                thread_id=thread_id,
                expected_continuation_id=expected_continuation_id,
                request_id=request_id,
            )

    async def task_review(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str,
        task_id: str,
    ) -> ReviewView:
        async with self._operation():
            return await self._terminal_projections.task_review(
                thread_id=thread_id,
                expected_continuation_id=expected_continuation_id,
                task_id=task_id,
            )

    async def child_review(
        self,
        *,
        parent_thread_id: str,
        execution_id: str,
    ) -> ReviewView:
        async with self._operation():
            return await self._terminal_projections.child_review(
                parent_thread_id=parent_thread_id,
                execution_id=execution_id,
            )

    async def create_thread(
        self,
        *,
        defaults: NewThreadDefaults | RootThreadDefaults | None = None,
        title: str | None = None,
        thread_id: str | None = None,
        coordinator_thread_id: str | None = None,
        coordinator: bool = False,
        acp_options: AcpOptionSelection | None = None,
        app_id: str | None = None,
        app_key: str | None = None,
        hidden: bool = False,
    ) -> ThreadSummary:
        async with self._operation():
            selected = (
                RootThreadDefaults.from_surface(defaults) if isinstance(defaults, NewThreadDefaults) else defaults
            )
            if app_id is not None and app_key is not None:
                existing = await self._store.threads.app_thread(app_id, app_key)
                if existing is not None:
                    return await self._projections.get_thread(existing.thread_id)
            thread = await self._threads.create(
                defaults=selected,
                app_id=app_id,
                app_key=app_key,
                hidden=hidden,
                acp_options=acp_options,
                title=title,
                thread_id=thread_id,
                coordinator_thread_id=coordinator_thread_id,
                coordinator=coordinator,
            )
            await self._summary_hub.publish(kind="thread", thread_id=thread.thread_id)
            if coordinator_thread_id is not None:
                await self._summary_hub.publish(kind="thread", thread_id=coordinator_thread_id)
            return await self._projections.get_thread(thread.thread_id)

    async def thread_links(self, thread_id: str, *, refresh: LinkRefresh = "sync") -> ThreadLinksView:
        async with self._operation():
            return await self._thread_links.view(thread_id, refresh=refresh)

    async def unlink_thread_resource(self, thread_id: str, kind: ThreadLinkKind, target: str) -> None:
        async with self._operation():
            await self._thread_links.unlink(thread_id, kind, target)

    async def fork_thread(
        self, thread_id: str, *, local_roots: tuple[str, ...] | None = None, default_environment: str | None = None
    ) -> ThreadSummary:
        """Copy an independent ordinary Thread without admitting a Run."""
        async with self._operation():
            thread = await self._threads.fork(
                thread_id, files=self._thread_files, local_roots=local_roots, default_environment=default_environment
            )
            await self._summary_hub.publish(kind="thread", thread_id=thread.thread_id)
            return await self._projections.get_thread(thread.thread_id)

    async def branch_points(self, thread_id: str) -> BranchPoints:
        async with self._operation(), self._root_runs.message_branch_source(thread_id) as active:
            return await self._threads.branch_points(thread_id, active)

    async def branch_thread(
        self,
        thread_id: str,
        request: BranchRequest,
        *,
        local_roots: tuple[str, ...] | None = None,
        default_environment: str | None = None,
    ) -> ThreadSummary:
        async with self._operation():
            async with self._root_runs.message_branch_source(thread_id) as active:
                thread = await self._threads.fork(
                    thread_id,
                    files=self._thread_files,
                    branch=request,
                    active=active,
                    local_roots=local_roots,
                    default_environment=default_environment,
                )
            await self._summary_hub.publish(kind="thread", thread_id=thread.thread_id)
            return await self._projections.get_thread(thread.thread_id)

    async def edit_thread_message(
        self,
        *,
        thread_id: str,
        selection: MessageEditSelection,
        prompt: ComposerInput,
        skill_references: tuple[SkillReference, ...] = (),
    ) -> MessageEditReceipt:
        """Stop the selected operation, replace its history suffix, and admit the new input."""
        async with self._operation(), self._root_runs.reserve_message_edit(thread_id) as (active, reservation):
            await self._require_no_suspended_schedule(thread_id)
            target = await self._threads.message_edit_target(
                thread_id,
                turn_key=selection.turn_key,
                expected_source=selection.expected_source,
                attachment_ids=prompt.attachment_ids,
                settled_at=self._root_runs.settled_message_checkpoint(thread_id, selection.expected_source),
                active=active,
            )
            submitted = SubmittedPrompt.capture(
                prompt, mode="normal", skill_references=skill_references, author_scope="owner", had_app_context=False
            )
            prepared = await self._prepare_user_input(thread_id, submitted.input(), skill_references=skill_references)
            stopped_at = (
                await self._root_runs.stop_for_message_edit(target.receipt_id)
                if target.receipt_id is not None
                else None
            )

            async def prepare() -> MessageRewind:
                return await self._threads.prepare_message_rewind(target, stopped_at)

            edited_thread: Thread | None = None

            async def select(
                rewind: MessageRewind, composition: ObjectRef, durable: tuple[ThreadExecution, SubmittedPrompt] | None
            ) -> Thread:
                nonlocal edited_thread
                await self._acp_sessions.retire(thread_id)
                selected = await self._threads.select_message_rewind(rewind, composition, edit_prompt=durable)
                edited_thread = selected
                try:
                    await self._reset_context_runtime(thread_id)
                except Exception:
                    get_logger(__name__).warning("Could not clear stale Thread runtime state", exc_info=True)
                return selected

            receipt = await self._root_runs.submit_prompt(
                thread_id=thread_id,
                prompt=append_surface_provenance(prepared, "webui"),
                touch=True,
                human_input=True,
                edit=MessageEditAdmission(reservation, prepare, select),
                submitted_prompt=submitted,
            )
            assert edited_thread is not None and edited_thread.continuation is not None
            self._tool_executions.retry(thread_id, refresh=True)
            await self._summary_hub.publish(kind="thread", thread_id=thread_id)
            await self._summary_hub.publish(kind="thread_work", thread_id=thread_id, work_sections=("tasks", "notes"))
            return MessageEditReceipt(
                receipt=receipt,
                continuation_id=edited_thread.continuation.logical_digest,
                history_revision=edited_thread.history_revision,
            )

    async def promote_coordinator(self, thread_id: str) -> ThreadSummary:
        """Convert an idle independent root without replacing its conversation."""
        async with self._operation():
            async with self._root_runs.require_inactive(thread_id):
                thread = await self._threads.get(thread_id)
                if thread.schedule_id is not None:
                    raise ThreadError("Manage generated chats from Schedules.", code="schedule_thread_owned")
                if thread.read_model is not None and thread.read_model.deferred_requests is not None:
                    raise ThreadError(
                        "Resolve pending decisions before converting this Thread.", code="thread_deferred_pending"
                    )
                if await self._threads.promote_coordinator(thread_id):
                    await self._acp_sessions.retire(thread_id)
            await self._summary_hub.publish(kind="thread", thread_id=thread_id)
            return await self._projections.get_thread(thread_id)

    async def set_auto_followup(self, thread_id: str, auto_followup: bool) -> ThreadSummary:
        async with self._operation():
            async with self._root_runs.configuration_fence(thread_id):
                await self._threads.set_auto_followup(thread_id, auto_followup)
            await self._summary_hub.publish(kind="thread", thread_id=thread_id)
            return await self._projections.get_thread(thread_id)

    async def preview_thread_configuration(
        self, *, defaults: NewThreadDefaults | RootThreadDefaults | None = None
    ) -> ResolvedThreadConfiguration:
        """Resolve creation without allocating a Thread or publishing its initial state."""
        async with self._operation():
            selected = (
                RootThreadDefaults.from_surface(defaults) if isinstance(defaults, NewThreadDefaults) else defaults
            )
            return await self._threads.preview_creation(selected)

    async def explain_thread_configuration(
        self,
        *,
        defaults: NewThreadDefaults | RootThreadDefaults | None = None,
        coordinator_thread_id: str | None = None,
    ) -> ThreadConfigurationResolution:
        async with self._operation():
            selected = (
                RootThreadDefaults.from_surface(defaults) if isinstance(defaults, NewThreadDefaults) else defaults
            )
            return await self._threads.explain_creation(selected, coordinator_thread_id=coordinator_thread_id)

    async def inspect_agent_tool_search(self, agent_id: str) -> AgentToolSearchView:
        async with self._operation():
            source = await self._configurations.current()
            if source is None or agent_id not in source.agents:
                raise HarnessUiError("The accepted Agent does not exist.", code="agent_not_found")
            agent = source.agents[agent_id]
            return agent_tool_search_view(
                source,
                agent,
                mcp_server_ids=self._mcp_app_owners.resolver.effective_mcp_server_ids(
                    source, source.selected_mcp_servers(agent)
                ),
            )

    async def inspect_operation_configuration(self, receipt_id: str) -> CapturedConfiguration | None:
        async with self._operation():
            reference = await self._root_runs.composition_reference(receipt_id)
            if reference is None:
                return None
            value = await self._store.objects.read_model(reference, ResolvedRunComposition)
            return captured_configuration(reference.logical_digest, value)

    async def inspect_thread_configuration(self, thread_id: str) -> ThreadConfigurationInspection:
        async with self._operation():
            thread = await self._threads.get(thread_id)
            source = await self._configurations.current()
            directories_available = True
            try:
                selected = await self._threads.effective_configuration(thread, generation=source)
            except ThreadError as exc:
                if exc.code not in {"coordinator_directories_unavailable", "thread_project_missing"}:
                    raise
                selected = thread.configuration
                directories_available = False
            directory_origin = (
                "thread" if selected.working_directory_mode == "custom" else selected.working_directory_mode
            )
            agent = (
                source.agents.get(selected.agent_source.id)
                if source is not None and selected.agent_source.kind == "agent"
                else None
            )
            bot = (
                self._mcp_app_owners.resolver.resolve_agent(source, ThreadCompositionSelection.from_thread(thread))
                if source is not None and selected.agent_source.kind == "bot" and source.bot_model_id is not None
                else None
            )
            active = await self._root_runs.active(thread_id)
            captured = None
            origin: Literal["active_operation", "selected_continuation", "none"] = "none"
            continuation_id = None
            if active is not None:
                origin = "active_operation"
                captured = await self.inspect_operation_configuration(active.receipt.receipt_id)
            elif thread.continuation is not None:
                saved = await context_header(self._store, thread)
                assert saved.run_composition is not None
                value = await self._store.objects.read_model(saved.run_composition, ResolvedRunComposition)
                # Forks retain the source composition as provenance, but have no capture of their own yet.
                if value.thread_id == thread_id:
                    origin = "selected_continuation"
                    continuation_id = thread.continuation.logical_digest
                    captured = captured_configuration(saved.run_composition.logical_digest, value)
            controls_error = None
            if source is not None:
                try:
                    check_thread_model_controls(source, selected)
                except ThreadError as error:
                    controls_error = str(error)
            return ThreadConfigurationInspection(
                thread_id=thread_id,
                coordinator_thread_id=(await self._store.threads.worker_owners((thread_id,))).get(thread_id),
                working_directories_available=directories_available,
                next_run=ThreadConfigurationResolution(
                    configuration=selected,
                    provenance=ConfigurationProvenance(
                        project_id="thread",
                        agent_source="thread",
                        default_model_id="thread" if selected.default_model_id is not None else "agent",
                        model_controls="agent" if selected.model_controls.is_empty() else "thread",
                        local_roots=directory_origin,
                        environment_profile_id="thread",
                        environment_bindings=directory_origin,
                        default_environment=directory_origin,
                        browser_bindings=directory_origin,
                        harness_plugin_ids="thread",
                        environment_run_extension_ids="thread",
                        mcp_server_ids="thread",
                    ),
                ),
                next_generation_digest=None if source is None else source.source_digest,
                next_model_id=(
                    source.document.live.model
                    if selected.agent_source.kind == "live" and source is not None and source.document.live is not None
                    else source.memory_organization_model_id
                    if thread.memory_scope is not None and source is not None
                    else source.bot_model_id
                    if selected.agent_source.kind == "bot" and source is not None
                    else selected.default_model_id or (None if agent is None else agent.model)
                ),
                next_model_controls_error=controls_error,
                next_capability_ids=(
                    ("working_state", "runtime_context", "user_interaction", "dynamic_environment")
                    if selected.agent_source.kind == "live"
                    else tuple(item.capability for item in bot.capabilities)
                    if bot is not None
                    else ()
                    if agent is None
                    else tuple(item.capability for item in agent.capabilities)
                ),
                next_tool_search=(
                    None
                    if agent is None or source is None
                    else agent_tool_search_view(
                        source,
                        agent,
                        mcp_server_ids=self._mcp_app_owners.resolver.effective_mcp_server_ids(
                            source, selected.mcp_server_ids
                        ),
                        harness_plugin_ids=selected.harness_plugin_ids,
                    )
                ),
                captured=captured,
                capture_source=origin,
                receipt_id=None if active is None else active.receipt.receipt_id,
                run_id=None if active is None else active.run_id,
                continuation_id=continuation_id,
            )

    async def preview_project_defaults(
        self, *, thread_id: str, environments_only: bool = False
    ) -> ProjectDefaultsPreview:
        async with self._operation():
            return await self._threads.preview_project_defaults(thread_id, environments_only=environments_only)

    async def apply_project_defaults(
        self, *, thread_id: str, request: ProjectDefaultsApply, environments_only: bool = False
    ) -> ThreadSummary:
        # Serialize with this App's generation acceptance, not with Agent execution.
        async with self._operation(), self._configuration_lock:
            async with self._root_runs.configuration_fence(thread_id):
                with CancelScope(shield=True):
                    thread = await self._threads.require_interactive(thread_id)
                    updated = await self._threads.apply_project_defaults(
                        thread_id=thread_id,
                        expected_version=request.expected_version,
                        defaults_digest=request.defaults_digest,
                        environments_only=environments_only,
                    )
                    acp = await self._configuration_committed(thread, updated)
            return await self._publish_configuration_change(thread, updated, acp=acp)

    async def mcp_status(self, thread_id: str) -> tuple[McpIntegrationView, ...]:
        async with self._operation():
            await self._threads.get(thread_id)
            return (
                tuple(
                    McpIntegrationView(
                        thread_id=item.thread_id,
                        server_id=item.server_id,
                        generation=item.generation,
                        connected=item.connected,
                        retired=item.retired,
                    )
                    for item in self._mcp_connections.current()
                    if item.thread_id == thread_id
                )
                if self._mcp_connections is not None
                else ()
            )

    async def close_mcp_integration(self, thread_id: str, server_id: str) -> None:
        async with self._operation():
            await self._threads.get(thread_id)
            if self._mcp_connections is not None:
                await self._mcp_connections.close_integration(thread_id, server_id)
            await self._summary_hub.publish(kind="thread", thread_id=thread_id)

    async def acp_options(self, thread_id: str, change: AcpOptionChange | None = None) -> tuple[AcpOption, ...]:
        async with self._operation():
            return await self._root_runs.acp_options(thread_id, change)

    async def prepare_inbound_acp(
        self,
        thread_id: str,
        scope: InboundAcpScope,
        change: AcpOptionChange | None = None,
    ) -> tuple[AcpOption, ...]:
        async with self._operation():
            return await self._root_runs.prepare_inbound_acp(thread_id, scope, change)

    async def cached_inbound_acp_options(self, thread_id: str, scope: InboundAcpScope) -> tuple[AcpOption, ...]:
        async with self._operation():
            return await self._root_runs.cached_inbound_acp_options(thread_id, scope)

    async def close_inbound_acp(self, thread_id: str) -> None:
        async with self._operation():
            await self._acp_sessions.retire(thread_id)

    async def cached_inbound_acp_commands(self, thread_id: str, scope: InboundAcpScope) -> tuple[AcpCommand, ...]:
        async with self._operation():
            return await self._root_runs.cached_inbound_acp_commands(thread_id, scope)

    async def acp_commands(self, thread_id: str) -> tuple[AcpCommand, ...]:
        async with self._operation():
            return await self._root_runs.acp_commands(thread_id)

    async def acp_agent_options(
        self,
        agent_id: str,
        project_id: str | None,
        request: AcpOptionPreviewChange | None = None,
        *,
        coordinator_thread_id: str | None = None,
    ) -> AcpOptionsPreview:
        async with self._operation():
            source = await self._configurations.current()
            if source is None or (resource := source.acp_agents.get(agent_id)) is None:
                raise HarnessUiError("The external Agent is not configured.", code="acp_agent_missing")
            defaults = (
                RootThreadDefaults(agent_id=agent_id)
                if coordinator_thread_id is not None and project_id is None
                else RootThreadDefaults(agent_id=agent_id, project_id=project_id)
            )
            if request is not None and request.defaults is not None:
                defaults = replace(RootThreadDefaults.from_surface(request.defaults), agent_id=agent_id)
            configuration = (
                await self._threads.resolve_creation(source, defaults, coordinator_thread_id)
            ).configuration
            cwd = self._threads.acp_workspace(configuration)
            return await self._acp_sessions.preview_options(resource, cwd, request)

    async def acp_agent_usage(self, agent_id: str, *, force: bool = False) -> AcpAgentUsage:
        async with self._operation():
            source = await self._configurations.current()
            resource = source.acp_agents.get(agent_id) if source is not None else None
            if resource is None:
                raise HarnessUiError("The external Agent is not configured.", code="acp_agent_missing")
            if resource.preset != "antigravity":
                raise HarnessUiError(
                    "Quota usage is supported only for Antigravity ACP agents.", code="acp_usage_unsupported"
                )

            async def probe() -> AcpAgentUsage:
                # The shared probe may outlive the requesting client.
                with TemporaryDirectory(prefix="a13n-acp-usage-") as cwd:
                    return await probe_acp_usage(resource, cwd)

            with TemporaryDirectory(prefix="a13n-acp-lookup-") as cwd:
                transport, availability = resolve_local_transport(resource, cwd, check_npx=False)
            if availability == "missing":
                self._acp_usage_cache.invalidate(transport.executable)
                return await probe()
            return await self._acp_usage_cache.get(transport.executable, probe, force=force)

    async def acp_auth(self, agent_id: str, request: AcpAuthRequest) -> AcpAuthStatus:
        async with self._operation():
            source = await self._configurations.current()
            resource = source.acp_agents.get(agent_id) if source is not None else None
            if resource is None:
                raise HarnessUiError("The external Agent is not configured.", code="acp_agent_missing")
            return await self._run_acp_auth(resource, request, auth_input_scope(agent_id))

    async def acp_preset_auth(self, request: AcpPresetAuthRequest) -> AcpAuthStatus:
        async with self._operation():
            return await self._run_acp_auth(
                request.resource("acp-setup-preview", "ACP Agent"), request, ACP_SETUP_AUTH_SCOPE
            )

    async def _run_acp_auth(self, resource: AcpAgentResource, request: AcpAuthRequest, scope: str) -> AcpAuthStatus:
        if scope in self._acp_auth_active:
            raise HarnessUiError("An authentication operation is already active for this Agent.", code="acp_auth_busy")
        self._acp_auth_active.add(scope)
        try:
            with TemporaryDirectory(prefix="a13n-acp-auth-") as cwd:
                return await acp_auth(resource, Path(cwd), request, self._mcp_inputs, scope=scope)
        finally:
            self._acp_auth_active.discard(scope)
            if request.action != "probe":
                self._acp_usage_cache.invalidate()
                with CancelScope(shield=True):
                    await self._acp_sessions.clear_previews()
                    await self._summary_hub.publish(kind="acp_catalog_reset")

    async def acp_auth_inputs(self, agent_id: str) -> tuple[McpInputRequestView, ...]:
        return await self._acp_input_requests(auth_input_scope(agent_id))

    async def acp_preset_auth_inputs(self) -> tuple[McpInputRequestView, ...]:
        return await self._acp_input_requests(ACP_SETUP_AUTH_SCOPE)

    async def _acp_input_requests(self, scope: str) -> tuple[McpInputRequestView, ...]:
        async with self._operation():
            if self._mcp_inputs is None or scope not in self._acp_auth_active:
                return ()
            return tuple(view for view in self._mcp_inputs.requests({scope}) if view.state == "pending")

    async def respond_acp_auth_input(
        self, agent_id: str, request_id: str, response: McpInputResponse
    ) -> McpInputRequestView:
        return await self._respond_acp_input(auth_input_scope(agent_id), request_id, response)

    async def respond_acp_preset_auth_input(self, request_id: str, response: McpInputResponse) -> McpInputRequestView:
        return await self._respond_acp_input(ACP_SETUP_AUTH_SCOPE, request_id, response)

    async def _respond_acp_input(self, scope: str, request_id: str, response: McpInputResponse) -> McpInputRequestView:
        async with self._operation():
            if self._mcp_inputs is None or scope not in self._acp_auth_active:
                raise HarnessUiError("Interactive input is unavailable.", code="mcp_input_not_found")
            return await self._mcp_inputs.respond({scope}, request_id, response)

    async def _mcp_input_scope(self, thread_id: str) -> set[str]:
        await self._threads.get(thread_id)
        result = {thread_id}
        if self._mcp_inputs is not None:
            for candidate in self._mcp_inputs.thread_ids():
                current = await self._store.threads.get(candidate)
                while current is not None and current.parent_thread_id is not None:
                    if current.parent_thread_id == thread_id:
                        result.add(candidate)
                        break
                    current = await self._store.threads.get(current.parent_thread_id)
        return result

    async def mcp_input_requests(self, thread_id: str) -> tuple[McpInputRequestView, ...]:
        async with self._operation():
            scope = await self._mcp_input_scope(thread_id)
            return self._mcp_inputs.requests(scope) if self._mcp_inputs is not None else ()

    async def respond_mcp_input(
        self,
        thread_id: str,
        request_id: str,
        response: McpInputResponse,
        *,
        before_resolve: Callable[[], None] | None = None,
    ) -> McpInputRequestView:
        async with self._operation():
            if self._mcp_inputs is None:
                raise HarnessUiError("Interactive MCP input is unavailable.", code="mcp_input_unavailable")
            return await self._mcp_inputs.respond(
                await self._mcp_input_scope(thread_id), request_id, response, before_resolve=before_resolve
            )

    async def extend_mcp_input(self, thread_id: str, request_id: str) -> McpInputDeadlineView:
        async with self._operation():
            try:
                scope = await self._mcp_input_scope(thread_id)
            except ThreadError as exc:
                if exc.code != "thread_missing":
                    raise
                raise ThreadError(str(exc), code="thread_not_found") from exc
            if self._mcp_inputs is None:
                raise HarnessUiError("MCP input request is unavailable.", code="mcp_input_not_found")
            view = await self._mcp_inputs.extend(scope, request_id)
            assert view.server_time is not None
            return McpInputDeadlineView(
                request_id=view.request_id,
                expires_at=view.expires_at,
                server_time=view.server_time,
                can_extend=view.can_extend,
            )

    async def open_mcp_app(self, thread_id: str, reference: AppReference) -> AppPresentation:
        async with self._operation():
            thread = await self._threads.get(thread_id)
            source = await self._configurations.current()
            if source is None or not source.document.webui.mcp_apps.enabled or self._mcp_apps is None:
                raise HarnessUiError("MCP Apps are disabled.", code="mcp_apps_disabled")
            if reference.thread_id != thread_id:
                raise HarnessUiError("App belongs to another Thread.", code="mcp_app_reference_invalid")
            if thread.parent_thread_id is not None:
                retained = await self._subagent_operator.retains_mcp_app(
                    reference, parent_thread_id=thread.parent_thread_id
                )
            else:
                retained = await self._live_hub.retains_mcp_app(reference)
                if not retained:
                    retained = await self._projections.retains_mcp_app(reference)
            if not retained:
                raise HarnessUiError("App is not in retained Thread history.", code="mcp_app_reference_invalid")
            return await self._mcp_apps.read(reference)

    def _apps(self) -> AppOperations:
        if self._mcp_operations is None:
            raise HarnessUiError("Interactive MCP Apps are unavailable.", code="mcp_apps_disabled")
        return self._mcp_operations

    async def activate_mcp_app(self, thread_id: str, reference: AppReference) -> AppView:
        # Opening checks retained presentation access independently of today's activation authority.
        await self.open_mcp_app(thread_id, reference)
        async with self._operation():
            return await self._apps().activate(reference)

    async def call_mcp_app_tool(self, thread_id: str, view_id: str, request: AppToolRequest) -> AppOperation:
        async with self._operation():
            return await self._apps().call_tool(thread_id, view_id, request)

    async def read_mcp_app_resource(
        self, thread_id: str, view_id: str, request: AppResourceRequest
    ) -> dict[str, JsonValue]:
        async with self._operation():
            return await self._apps().read_resource(thread_id, view_id, request)

    async def get_mcp_app_operation(self, thread_id: str, view_id: str, request_key: str) -> AppOperation:
        async with self._operation():
            return self._apps().get_operation(thread_id, view_id, request_key)

    async def decide_mcp_app_operation(
        self, thread_id: str, view_id: str, request_key: str, *, approve: bool
    ) -> AppOperation:
        async with self._operation():
            return self._apps().decide(thread_id, view_id, request_key, approve=approve)

    async def send_mcp_app_message(self, thread_id: str, view_id: str, request: AppMessageRequest) -> AppMessageReceipt:
        async with self._operation():
            return self._apps().send_message(thread_id, view_id, request, self._submit_app_message)

    async def get_mcp_app_message(self, thread_id: str, view_id: str, request_key: str) -> AppMessageReceipt:
        async with self._operation():
            return self._apps().get_message(thread_id, view_id, request_key)

    async def _submit_app_message(self, view: AppView, parts: tuple[str, ...]) -> RootRunReceipt:
        return await self.submit_thread(
            thread_id=view.root_thread_id, prompt=ComposerInput(parts=parts), input_surface="webui", mcp_app_view=view
        )

    async def update_mcp_app_context(self, thread_id: str, view_id: str, value: AppContextUpdate) -> AppContext:
        async with self._operation():
            return await self._apps().update_context(thread_id, view_id, value)

    async def discard_mcp_app_context(self, thread_id: str, view_id: str) -> None:
        async with self._operation():
            self._apps().discard_context(thread_id, view_id)

    async def close_mcp_app_view(self, thread_id: str, view_id: str) -> None:
        async with self._operation():
            self._apps().close_view(thread_id, view_id)

    async def open_side(self, thread_id: str, question: str | None = None, *, fresh: bool = False) -> SideFrame:
        @asynccontextmanager
        async def idle_acp_source() -> AsyncGenerator[bool]:
            async with self._root_runs.message_branch_source(thread_id) as active:
                yield active is None

        async with self._operation(), self._root_runs.configuration_fence(thread_id):
            thread = await self._threads.side_source(thread_id)

            async def pin() -> SideBoundary:
                selected = thread
                retries = 2
                while True:
                    try:
                        prepare = await self._root_executor.side_runner_factory(selected, idle_acp_source)
                    except StoreConflictError as exc:
                        # An active Run can select a new checkpoint while the source is being read.
                        if exc.code != "thread_continuation_conflict" or retries == 0:
                            raise
                        retries -= 1
                        selected = await self._threads.side_source(thread_id)
                    else:
                        reference = selected.continuation
                        return SideBoundary(reference.logical_digest if reference else None, prepare)

            frame = await self._sides.open(thread_id, question, pin=pin, fresh=fresh)
            if frame.accepted and frame.side is not None:
                try:
                    # Closing an older side can delay admission past parent deletion.
                    await self._threads.side_source(thread_id)
                except HarnessUiError:
                    await self._sides.close(thread_id, frame.side.side_id)
                    raise
            return frame

    async def send_side(self, thread_id: str, side_id: str, question: str) -> SideFrame:
        async with self._operation(), self._root_runs.configuration_fence(thread_id):
            await self._threads.side_source(thread_id)
            return await self._sides.send(thread_id, side_id, question)

    async def cancel_side(self, thread_id: str, side_id: str, turn_id: str) -> SideFrame:
        async with self._operation():
            return await self._sides.cancel(thread_id, side_id, turn_id)

    async def close_side(self, thread_id: str, side_id: str) -> None:
        async with self._operation():
            await self._sides.close(thread_id, side_id)

    async def side_events(self, thread_id: str) -> AsyncGenerator[SideEvent]:
        await self._threads.get(thread_id)
        async with self._sides.subscribe(thread_id) as (initial, queue):
            yield initial
            while True:
                yield await queue.get()

    async def get_thread(
        self, thread_id: str, *, pending_prompt_scope: Literal["owner", "guest"] | None = None
    ) -> ThreadDetail:
        async with self._operation():
            return await self._projections.detail(
                thread_id,
                acp_live_peer=self._acp_sessions.live_peer_usage(thread_id),
                pending_prompt_scope=pending_prompt_scope,
            )

    async def list_threads(
        self,
        *,
        memory: bool = False,
        projectless: bool = False,
        include_hidden: bool = False,
        exclude_app_threads: bool = False,
        app_id: str | None = None,
        query: str | None = None,
        project_id: str | None = None,
        include_archived: bool = False,
        unread: bool | None = None,
        project_ids: tuple[str, ...] | None = None,
        coordinator_thread_id: str | None = None,
        independent_only: bool = False,
        sort: Literal["updated", "activity", "touched"] = "updated",
        cursor: str | None = None,
        limit: int = 20,
    ) -> ThreadPage:
        async with self._operation():
            return await self._projections.list_threads(
                memory=memory,
                projectless=projectless,
                include_hidden=include_hidden,
                exclude_app_threads=exclude_app_threads,
                app_id=app_id,
                query=query,
                project_id=project_id,
                include_archived=include_archived,
                unread=unread,
                project_ids=project_ids,
                coordinator_thread_id=coordinator_thread_id,
                independent_only=independent_only,
                sort=sort,
                cursor=cursor,
                limit=limit,
            )

    async def read_saved_output(
        self, thread_id: str, target: SavedOutputTarget, *, offset: int = 0, limit: int = 64 * 1024
    ) -> SavedOutputView:
        async with self._operation():
            return await self._saved_outputs.output(thread_id, target, offset=offset, limit=limit)

    async def read_saved_tool_output(
        self, thread_id: str, target: SavedToolOutputTarget, *, offset: int = 0, limit: int = 64 * 1024
    ) -> SavedToolOutputView:
        async with self._operation():
            return await self._saved_outputs.output(thread_id, target, offset=offset, limit=limit)

    async def saved_tool_output_targets(
        self, thread_id: str, continuation_id: str, display_ids: tuple[str, ...]
    ) -> tuple[SavedToolOutputTarget, ...]:
        async with self._operation():
            return await self._saved_outputs.tool_targets(thread_id, continuation_id, display_ids)

    async def saved_child_tool_output_targets(
        self, parent_thread_id: str, execution_id: str, call_ids: tuple[str, ...]
    ) -> tuple[SavedToolOutputTarget, ...]:
        async with self._operation():
            return await self._saved_outputs.child_tool_targets(parent_thread_id, execution_id, call_ids)

    async def saved_child_outputs(
        self, parent_thread_id: str, execution_id: str, *, cursor: str | None = None, limit: int = 20
    ) -> SavedChildOutputPage:
        async with self._operation():
            return await self._saved_outputs.child_outputs(parent_thread_id, execution_id, cursor=cursor, limit=limit)

    async def lookup_thread_activity(self, *, thread_ids: tuple[str, ...]) -> tuple[ThreadActivityView, ...]:
        async with self._operation():
            return await self._terminal_projections.lookup_thread_activity(thread_ids)

    async def lookup_threads(self, *, thread_ids: tuple[str, ...], memory: bool = False) -> ThreadPage:
        async with self._operation():
            return await self._projections.lookup_threads(thread_ids, memory=memory)

    async def mark_thread_unread(self, thread_id: str) -> ThreadSummary:
        async with self._operation():
            await self._threads.mark_unread(thread_id)
            await self._summary_hub.publish(kind="thread", thread_id=thread_id)
            return await self._projections.get_thread(thread_id)

    async def acknowledge_threads_read(self, request: ThreadReadAcknowledgement) -> ThreadPage:
        async with self._operation():
            changed = await self._store.threads.acknowledge_read(request.threads)
            for thread_id in changed:
                await self._summary_hub.publish(kind="thread", thread_id=thread_id)
            return await self._projections.lookup_threads(tuple(item.thread_id for item in request.threads))

    async def memory_files(self, *, project_id: str | None = None) -> tuple[MemoryFileEntry, ...]:
        async with self._operation():
            store = await self._memory_store(project_id)
            return tuple(MemoryFileEntry.model_validate(entry, from_attributes=True) for entry in await store.list())

    async def memory_file(self, *, path: str, project_id: str | None = None) -> MemoryFileText:
        async with self._operation():
            store = await self._memory_store(project_id)
            try:
                return MemoryFileText.model_validate(await store.read(path), from_attributes=True)
            except MemoryStoreError as exc:
                raise ThreadError(str(exc), code=f"memory_{exc.code}") from exc

    async def _memory_store(self, project_id: str | None) -> DirectoryFileStore:
        source = await self._configurations.current()
        if source is None or not source.document.memory.enabled:
            raise ThreadError("Memory is disabled.", code="memory_disabled")
        if project_id is not None and project_id not in source.projects:
            raise ThreadError("Project is not configured.", code="project_not_found")
        scope = memory_scopes(self._require_configuration_path().parent, project_id)[-1]
        return DirectoryFileStore(scope.root)

    async def get_thread_display(self, scope: DisplayAccess, thread_id: str, query: DisplayQuery) -> DisplayWindow:
        async with self._operation():
            return await self._store.display_reader.read_window(
                scope,
                thread_id,
                query.continuation_id,
                limit=query.limit,
                window=query.window,
                cursor=query.cursor,
                turn_id=query.turn_id,
                item=(query.item_id, query.ordinal)
                if query.item_id is not None and query.ordinal is not None
                else None,
            )

    async def get_thread_display_content(
        self,
        scope: DisplayAccess,
        thread_id: str,
        continuation_id: str,
        item_id: str,
        ordinal: int,
        field: str,
        ref_id: str,
    ) -> DisplayValue:
        async with self._operation():
            return await self._store.display_reader.read_field_content(
                scope, thread_id, continuation_id, item_id, ordinal, field, ref_id
            )

    async def get_thread_conversation(
        self, *, thread_id: str, expected_continuation_id: str | None = None
    ) -> TranscriptPage:
        async with self._operation():
            return await self._projections.conversation(thread_id, expected_continuation_id)

    async def get_thread_transcript(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        turn_id: str | None = None,
        before_position: int | None = None,
    ) -> TranscriptPage:
        async with self._operation():
            return await self._projections.transcript(
                thread_id=thread_id,
                expected_continuation_id=expected_continuation_id,
                cursor=cursor,
                limit=limit,
                turn_id=turn_id,
                before_position=before_position,
            )

    async def get_thread_input_previews(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 100,
    ) -> InputPreviewPage:
        async with self._operation():
            return await self._projections.input_previews(
                thread_id=thread_id,
                expected_continuation_id=expected_continuation_id,
                cursor=cursor,
                limit=limit,
            )

    async def get_thread_input_history(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 12,
    ) -> InputHistoryPage:
        async with self._operation():
            return await self._projections.input_history(
                thread_id=thread_id, expected_continuation_id=expected_continuation_id, cursor=cursor, limit=limit
            )

    async def get_thread_inputs(
        self,
        *,
        thread_id: str,
        expected_continuation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 100,
        navigation_only: bool = False,
    ) -> TranscriptInputPage:
        async with self._operation():
            return await self._projections.transcript_inputs(
                thread_id=thread_id,
                expected_continuation_id=expected_continuation_id,
                cursor=cursor,
                navigation_only=navigation_only,
                limit=limit,
            )

    async def update_thread_configuration(
        self,
        *,
        thread_id: str,
        mutation: ThreadConfigurationMutation,
    ) -> ThreadSummary:
        async with self._operation():
            async with self._root_runs.configuration_fence(thread_id):
                with CancelScope(shield=True):
                    thread = await self._threads.require_interactive(thread_id)
                    if thread.parent_thread_id is not None:
                        raise AppStateError(
                            "Child Threads are managed through their parent execution.", code="child_thread_scoped"
                        )
                    updated = await self._threads.update_configuration(
                        thread_id=thread_id, mutation=mutation, notify=False
                    )
                    acp = await self._configuration_committed(thread, updated)
            return await self._publish_configuration_change(thread, updated, acp=acp)

    async def _configuration_committed(self, before: Thread, after: Thread) -> bool:
        acp = any(item.configuration.agent_source.kind == "acp_agent" for item in (before, after))
        await self._root_runs.configuration_committed(after.thread_id, uses_acp=acp)
        return acp

    async def _publish_configuration_change(self, before: Thread, after: Thread, *, acp: bool) -> ThreadSummary:
        thread_id = after.thread_id
        await self._threads.notify_configuration_changed(before, after)
        await self._retire_mcp_owners()
        await self._summary_hub.publish(kind="thread", thread_id=thread_id)
        if acp:
            await self._summary_hub.publish(kind="acp_options", thread_id=thread_id)
            await self._summary_hub.publish(kind="acp_commands", thread_id=thread_id)
        return await self._projections.get_thread(thread_id)

    async def patch_thread_configuration(
        self,
        *,
        thread_id: str,
        mutation: ThreadConfigurationMutationInput,
    ) -> ThreadSummary:
        patch = mutation.patch
        values: dict[str, object] = {}
        if "agent_id" in patch.model_fields_set:
            assert patch.agent_id is not None
            agent_source = configured_agent_source(patch.agent_id)
            values["agent_source"] = agent_source
            if agent_source.kind == "acp_agent":
                values["default_model_id"] = None
        values.update(patch.model_dump(exclude_unset=True, exclude={"agent_id"}))
        stored = StoredThreadConfigurationPatch.model_validate(values, strict=True)
        return await self.update_thread_configuration(
            thread_id=thread_id,
            mutation=ThreadConfigurationMutation(
                expected_version=mutation.expected_version,
                patch=stored,
            ),
        )

    async def touch_thread(self, thread_id: str) -> ThreadSummary:
        """Move a root Thread to recent navigation without changing its conversation."""

        async with self._operation():
            thread = await self._threads.require_interactive(thread_id)
            if thread.parent_thread_id is not None:
                raise ThreadError(
                    "Child Threads are managed through their parent execution.", code="child_thread_scoped"
                )
            await self._store.threads.touch(thread_id)
            await self._summary_hub.publish(kind="thread", thread_id=thread_id)
            return await self._projections.get_thread(thread_id)

    async def _require_no_suspended_schedule(self, thread_id: str) -> None:
        thread = await self._threads.get(thread_id)
        if (
            thread.continuation is not None
            and await self._store.schedules.suspended_origin(thread_id, thread.continuation.logical_digest) is not None
        ):
            raise ThreadError("Resolve the scheduled decision before changing chat history.", code="schedule_busy")

    async def compact_thread(
        self,
        *,
        thread_id: str,
        instruction: str,
        inbound_acp: InboundAcpScope,
        run_capabilities: tuple[AbstractCapability[AgentContext], ...],
        on_admitted: Callable[[RootRunReceipt], None],
        authorize: Callable[[], Awaitable[None]],
    ) -> RootRunReceipt:
        """Queue a fenced native compaction without appending an ordinary prompt."""
        async with self._operation():
            await self._threads.require_interactive(thread_id)
            return await self._root_runs.submit_compaction(
                thread_id=thread_id,
                instruction=instruction,
                inbound_acp=inbound_acp,
                run_capabilities=(*run_capabilities, *inbound_acp.capabilities(self._mcp_inputs)),
                on_admitted=on_admitted,
                authorize=authorize,
            )

    async def clear_thread_context(self, *, thread_id: str, expected_continuation_id: str) -> ThreadDetail:
        """Clear saved Agent context without running a model or deleting the transcript."""
        async with self._operation():
            async with self._root_runs.require_inactive(thread_id):
                await self._require_no_suspended_schedule(thread_id)
                await self._threads.clear_context(
                    thread_id=thread_id, expected_continuation_id=expected_continuation_id
                )
                self._root_runs.discard_waiting_goal(thread_id)
                await self._acp_sessions.retire(thread_id)
                await self._reset_context_runtime(thread_id)
            await self._summary_hub.publish(kind="thread", thread_id=thread_id)
            await self._summary_hub.publish(kind="thread_work", thread_id=thread_id, work_sections=("tasks", "notes"))
            return await self._projections.detail(thread_id)

    async def edit_thread_goal(
        self,
        *,
        thread_id: str,
        objective: str,
        expected_revision: int,
        expected_goal_id: str | None = None,
        expected_continuation_id: str | None = None,
        notify: bool = False,
    ) -> ThreadDetail:
        """Record objective changes at the active request boundary or the selected inactive head."""
        if not objective.strip():
            raise RunCoordinationError("A Goal objective must not be blank.", code="run_input_invalid")
        reference = None
        async with self._operation():
            async with self._root_runs.configuration_fence(thread_id):
                accepted = await self._root_runs.edit_active_goal(
                    thread_id,
                    objective,
                    expected_revision=expected_revision,
                    expected_goal_id=expected_goal_id,
                    expected_continuation_id=expected_continuation_id,
                    notify=notify,
                )
                if accepted is None:

                    def selected(previous: str, replacement: str, waiting: bool) -> None:
                        self._root_runs.replace_goal_checkpoint(thread_id, previous, replacement, waiting=waiting)

                    reference, state, _ = await self._threads.edit_goal(
                        thread_id=thread_id,
                        objective=objective,
                        expected_revision=expected_revision,
                        expected_goal_id=expected_goal_id,
                        expected_continuation_id=expected_continuation_id,
                        notify=notify,
                        files=self._thread_files,
                        is_waiting=lambda digest: self._root_runs.is_waiting_goal(thread_id, digest),
                        selected=selected,
                    )
                    if await self._store.publish_work(thread_id, reference, state):
                        await self._summary_hub.publish(
                            kind="thread_work", thread_id=thread_id, work_sections=("tasks", "notes")
                        )
            await self._summary_hub.publish(kind="thread", thread_id=thread_id)
            if notify and reference is not None:
                digest = reference.logical_digest

                async def authorize() -> None:
                    if not self._root_runs.is_waiting_goal(thread_id, digest):
                        raise RunCoordinationError("The waiting Goal has already changed.", code="goal_edit_conflict")

                try:
                    await self._root_runs.submit_prompt(
                        thread_id=thread_id,
                        prompt=(
                            ContentItem(
                                "The owner asked you to continue the revised Goal.",
                                ContentMetadata(
                                    display=False,
                                    source_id="a13n-harness-ui.goal-notify",
                                ),
                            ),
                        ),
                        authorize=authorize,
                        reject_deferred=True,
                    )
                except RunCoordinationError:
                    # A worker or the owner may already have woken the edited head.
                    if self._root_runs.is_waiting_goal(thread_id, digest):
                        raise
            detail = await self._projections.detail(thread_id)
            if accepted is not None:
                detail = detail.model_copy(update={"thread": detail.thread.model_copy(update={"goal": accepted})})
            return detail

    async def cancel_thread_goal(self, *, thread_id: str, expected_continuation_id: str) -> ThreadDetail:
        """End an inactive Coordinator Goal without changing the conversation or workers."""
        async with self._operation():
            async with self._root_runs.require_inactive(thread_id, clear_interaction=False):
                if not self._root_runs.is_waiting_goal(thread_id, expected_continuation_id):
                    raise StoreConflictError("The selected Goal is no longer waiting.", code="goal_cancel_conflict")

                def selected() -> None:
                    self._root_runs.discard_waiting_goal(thread_id)
                    self._summary_hub.publish_nowait(kind="thread", thread_id=thread_id)

                reference, state = await self._threads.cancel_goal(
                    thread_id=thread_id, expected_continuation_id=expected_continuation_id, selected=selected
                )
                try:
                    if await self._store.publish_work(thread_id, reference, state):
                        await self._summary_hub.publish(
                            kind="thread_work", thread_id=thread_id, work_sections=("tasks", "notes")
                        )
                except Exception:
                    get_logger(__name__).warning("Could not refresh saved work after ending Goal", exc_info=True)
            return await self._projections.detail(thread_id)

    async def _reset_context_runtime(self, thread_id: str) -> None:
        self._root_executor.forget_side_prefix(thread_id)
        self._root_runs.cancel_prediction(thread_id)
        self._tool_executions.clear_state(thread_id)
        if self._browsers is not None:
            self._browsers.handback.suppress(thread_id)
        draft = None
        async with self._shared_drafts_lock:
            if thread_id in self._shared_drafts or await self._store.drafts.get(thread_id) is not None:
                draft = await self._load_shared_draft(thread_id)
        if draft is not None:
            await draft.set_prediction(None)

    async def preview_thread_deletion(self, thread_id: str) -> ThreadDeletionPreview:
        async with self._operation():
            active_executions = await self._subagent_operator.active_execution_ids()
            preview = await self._threads.preview_deletion(
                thread_id,
                active_root_ids=self._root_runs.busy_thread_ids,
                active_execution_ids=active_executions,
                busy_thread_ids=self._tool_executions.busy_thread_ids(),
            )
            return preview.model_copy(update={"schedule_count": await self._store.schedules.attached_count(thread_id)})

    async def _stop_threads_for_deletion(
        self,
        *,
        fenced_roots: tuple[str, ...],
        reservation: Event,
        suppressed: set[str],
        timeout_seconds: float,
    ) -> frozenset[str]:
        root_set = frozenset(fenced_roots)
        family_ids = frozenset(await self._store.threads.family_thread_ids(fenced_roots))
        suppressed.update(family_ids)
        with move_on_after(timeout_seconds):
            while True:
                family_ids = frozenset(await self._store.threads.family_thread_ids(fenced_roots))
                suppressed.update(family_ids)
                self._tool_executions.cancel_deliveries(family_ids)
                root_events = await self._root_runs.cancel_threads(fenced_roots)
                child_events = await self._subagent_operator.cancel_for_roots(root_set, family_ids)
                non_terminal = set(await self._store.threads.non_terminal_tool_executions(tuple(family_ids)))
                for record in self._tool_executions.runtime.active:
                    if record.thread_id in family_ids:
                        non_terminal.add((record.thread_id, record.execution_id))
                for tid, eid in non_terminal:
                    existing = await self._tool_executions.runtime.info(tid, eid)
                    if existing is not None and existing.external_kind is not None:
                        try:
                            await self._store.tool_executions.settle_external(tid, eid, status="cancelled")
                        except ThreadError as exc:
                            if exc.code not in {"external_execution_conflict", "tool_execution_unavailable"}:
                                raise
                    else:
                        await self._tool_executions.runtime.cancel(tid, eid)
                wait_events = (*root_events, *child_events)
                if wait_events:
                    async with create_task_group() as group:
                        for event in wait_events:
                            group.start_soon(event.wait)
                family_ids = frozenset(await self._store.threads.family_thread_ids(fenced_roots))
                suppressed.update(family_ids)
                self._tool_executions.cancel_deliveries(family_ids)
                still_roots = self._root_runs.busy_thread_ids(fenced_roots, ignore_deletion=reservation)
                still_children = await self._subagent_operator.has_active_for_roots(root_set, family_ids)
                still_tools = self._tool_executions.has_active_work(family_ids) or bool(
                    await self._store.threads.non_terminal_tool_executions(tuple(family_ids))
                )
                if not still_roots and not still_children and not still_tools:
                    return family_ids
                await sleep(0.05)
        raise RunCoordinationError(
            "Active runs did not stop in time. Try deleting again in a moment.",
            code="thread_delete_stop_timeout",
        )

    async def delete_thread(
        self,
        *,
        thread_id: str,
        expected_version: int,
        delete_workers: bool = False,
        workers_digest: str | None = None,
        stop_active: bool = False,
        schedule_cleanup: bool = False,
        retention: tuple[RetentionSweep, RetentionPlan] | None = None,
    ) -> tuple[str, ...]:
        """Permanently remove a conversation (and confirmed Coordinator workers) with subagent history."""
        if delete_workers and workers_digest is None:
            raise ThreadError(
                "Confirm this Coordinator's worker chats before deleting it.",
                code="thread_workers_conflict",
            )
        if not delete_workers and workers_digest is not None:
            raise ThreadError(
                "Worker digest applies only when deleting a Coordinator's worker chats.",
                code="thread_workers_conflict",
            )
        async with self._operation():
            worker_ids = await self._store.threads.coordinator_worker_ids(thread_id) if delete_workers else ()
            if stop_active:
                target = await self._threads.require_deletable(thread_id, schedule_cleanup=schedule_cleanup)
                if target.metadata_version != expected_version:
                    raise StoreConflictError(
                        "The chat changed. Review it before deleting.", code="thread_metadata_conflict"
                    )
                if not delete_workers and await self._store.threads.coordinator_worker_ids(thread_id):
                    raise StoreConflictError(
                        "Delete this Coordinator's worker chats first.", code="thread_workers_conflict"
                    )
                if delete_workers and workers_digest != canonical_digest(worker_ids):
                    raise StoreConflictError(
                        "This Coordinator's worker chats changed. Review them before deleting.",
                        code="thread_workers_conflict",
                    )
            fenced_roots = tuple(sorted({thread_id, *worker_ids}))
            guarded_roots = fenced_roots if retention is None else retention[1].guards
            conflict_message = (
                "Wait for active worker chats, subagents, and tools to finish before deleting." if worker_ids else None
            )
            async with AsyncExitStack() as stack:
                reservation: Event | None = None
                suppressed_family: frozenset[str] = frozenset()
                if stop_active:
                    reservation = await stack.enter_async_context(self._root_runs.reserve_deletion(fenced_roots))
                    suppressed = await stack.enter_async_context(self._tool_executions.suppress_delivery(fenced_roots))
                    suppressed_family = await self._stop_threads_for_deletion(
                        fenced_roots=fenced_roots,
                        reservation=reservation,
                        suppressed=suppressed,
                        timeout_seconds=self._delete_stop_seconds,
                    )
                for root_id in guarded_roots:
                    await stack.enter_async_context(
                        self._root_runs.require_inactive(
                            root_id,
                            deletion_reservation=reservation,
                            conflict_message=conflict_message,
                            clear_interaction=not schedule_cleanup and retention is None,
                        )
                    )
                if retention is not None:
                    await self._require_retention_idle(retention[1])
                with CancelScope(shield=True):
                    owner = (await self._store.threads.worker_owners((thread_id,))).get(thread_id)
                    attached_schedules = await self._store.schedules.attached_count(thread_id)
                    if schedule_cleanup and await self._store.schedules.has_pending_question(thread_id):
                        raise ThreadError(
                            "This scheduled chat has an unanswered question.", code="schedule_thread_busy"
                        )
                    async with self._subagent_operator.guard_execution_admission() as active:
                        deleted = await self._threads.delete(
                            thread_id,
                            expected_version=expected_version,
                            active_execution_ids=active,
                            busy_thread_ids=self._tool_executions.busy_thread_ids(exclude_queued_for=suppressed_family),
                            delete_workers=delete_workers,
                            workers_digest=workers_digest,
                            fenced_worker_ids=frozenset(worker_ids),
                            schedule_cleanup=schedule_cleanup,
                            retention=retention,
                        )
                    for removed in deleted.thread_ids:
                        self._root_runs.discard_waiting_goal(removed)
                    for updated_draft_id in deleted.detached_draft_ids:
                        await self._summary_hub.publish(kind="draft", draft_id=updated_draft_id)
                    for removed in deleted.thread_ids:
                        self._root_executor.forget_side_prefix(removed)
                        await self._sides.close(removed)
                        await self._acp_sessions.retire(removed)
                        self._root_runs.cancel_prediction(removed)
                        self._tool_executions.forget(removed)
                        if self._tool_executions.store is not None:
                            await self._tool_executions.store.completion_owners.release(removed)
                        self._tool_executions.clear_state(removed)
                        if (draft := self._shared_drafts.pop(removed, None)) is not None:
                            draft.close()
                        if self._browsers is not None:
                            self._browsers.handback.suppress(removed)
                        await self._devices.browsers.retire_thread(removed)
                    await self._cleanup_deleted_thread_files(deleted.thread_ids)
                    await self._retire_mcp_owners()
                    for root_id in (thread_id, *worker_ids):
                        await self._summary_hub.publish(kind="thread", thread_id=root_id)
                    if owner is not None:
                        await self._summary_hub.publish(kind="thread", thread_id=owner)
                    if attached_schedules:
                        await self._summary_hub.publish(kind="schedule")
                return deleted.thread_ids

    async def update_thread_metadata(
        self,
        *,
        thread_id: str,
        mutation: ThreadMetadataMutation,
    ) -> ThreadSummary:
        async with self._operation():
            if mutation.patch.archived is True:
                async with self._root_runs.require_inactive(thread_id):
                    current = await self._store.threads.get(thread_id)
                    if current is None or not current.archived:
                        active_ids = await self._root_runs.active_thread_ids()
                        if thread_id in await self._store.threads.unarchived_worker_owners(active_ids):
                            raise RunCoordinationError(
                                "Wait for active workers to finish before archiving this Coordinator.",
                                code="thread_run_active",
                            )
                    await self._threads.update_metadata(thread_id=thread_id, mutation=mutation)
                    self._archive_effects(thread_id)
                await self._retire_mcp_owners()
            else:
                await self._threads.update_metadata(thread_id=thread_id, mutation=mutation)
            await self._summary_hub.publish(kind="thread", thread_id=thread_id)
            summary = await self._projections.get_thread(thread_id)
            if mutation.patch.archived and await self._store.schedules.attached_count(thread_id):
                await self._summary_hub.publish(kind="schedule")
            if mutation.patch.archived is not None and summary.coordinator_thread_id is not None:
                await self._summary_hub.publish(kind="thread", thread_id=summary.coordinator_thread_id)
            return summary

    def _archive_effects(self, thread_id: str) -> None:
        self._root_runs.discard_waiting_goal(thread_id)
        self._root_runs.cancel_prediction(thread_id)
        if self._browsers is not None:
            self._browsers.handback.suppress(thread_id)

    async def _require_retention_idle(self, plan: RetentionPlan) -> None:
        owner = plan.coordinator_id or plan.root_id
        if self._sides.active_thread_ids().intersection(plan.guards) or (
            await self._root_runs.has_pending_retention_delivery(owner)
        ):
            raise StoreConflictError("Chat has active work.", code="thread_run_active")

    async def _archive_for_retention(self, sweep: RetentionSweep, plan: RetentionPlan) -> None:
        async with self._operation(), AsyncExitStack() as stack:
            for root_id in plan.guards:
                await stack.enter_async_context(self._root_runs.require_inactive(root_id, clear_interaction=False))
            await self._require_retention_idle(plan)
            active = await stack.enter_async_context(self._subagent_operator.guard_execution_admission())
            with CancelScope(shield=True):
                archived = await self._store.retention.archive(
                    sweep, plan, busy=self._tool_executions.busy_thread_ids(), active_children=active
                )
                for thread_id in archived:
                    self._archive_effects(thread_id)
        if archived:
            await self._retire_mcp_owners()
            for thread_id in dict.fromkeys((*archived, plan.coordinator_id or plan.root_id)):
                await self._summary_hub.publish(kind="thread", thread_id=thread_id)

    async def _prune_thread_retention(self, *, now: datetime | None = None) -> None:
        source = await self._configurations.current()
        if source is None:
            return
        policy = source.document.thread_retention
        if policy.archive_after_days == policy.delete_after_archive_days == "never":
            return
        sweep = await self._store.retention.sweep(source.source_digest, policy, now or datetime.now(UTC))
        after = ""
        while rows := await self._store.retention.candidates(sweep, after=after):
            if await self._store.configurations.current_digest() != sweep.generation:
                return
            after = rows[-1][0]
            plans = await self._store.retention.plans(sweep, (identity for _, identity in rows))
            # Try each whole family before considering rolling worker expiry.
            handled_families: set[str] = set()
            for plan in plans:
                if plan.due_at > sweep.now or plan.coordinator_id in handled_families:
                    continue
                try:
                    if plan.action == "archive":
                        await self._archive_for_retention(sweep, plan)
                    else:
                        await self.delete_thread(
                            thread_id=plan.root_id,
                            expected_version=plan.versions[0][1],
                            delete_workers=bool(plan.workers),
                            workers_digest=canonical_digest(plan.workers) if plan.workers else None,
                            retention=(sweep, plan),
                        )
                except (RunCoordinationError, StoreConflictError, ThreadError) as exc:
                    if exc.code not in {
                        "thread_retention_conflict",
                        "thread_metadata_conflict",
                        "thread_workers_conflict",
                        "thread_run_active",
                        "thread_not_found",
                        "thread_missing",
                    }:
                        raise
                else:
                    if plan.workers:
                        handled_families.add(plan.root_id)

    async def _cleanup_deleted_thread_files(self, ids: tuple[str, ...]) -> None:
        object_files = ThreadFiles(self._store.layout.root, namespace="object-library")
        cleaned = [
            identity
            for identity in ids
            if await self._thread_files.remove(identity) and await object_files.remove(identity)
        ]
        if cleaned:
            for start in range(0, len(cleaned), 400):
                await self._store.retention.finish_file_cleanup(tuple(cleaned[start : start + 400]))

    async def _retry_deleted_thread_files(self) -> None:
        after = ""
        while identities := await self._store.retention.pending_file_cleanup(after=after):
            after = identities[-1]
            await self._cleanup_deleted_thread_files(identities)

    def page_presence(self) -> PagePresence:
        self._require_ready()
        return self._page_presence

    async def report_page_presence(self, participant_id: str, report: PresenceReport) -> None:
        async with self._operation():
            self._page_presence.report(participant_id, report)

    async def page_presence_snapshot(self, participant_id: str | None = None) -> PresenceFrame:
        async with self._operation():
            return await self._page_presence.snapshot(participant_id, self._page_unavailable_reason)

    async def _page_unavailable_reason(self, focus: PageFocus) -> str | None:
        try:
            if focus.root_thread_id is not None:
                thread = await self._threads.get(focus.root_thread_id)
                if thread.parent_thread_id is not None:
                    return "child_thread_scoped"
            target = focus.target
            if isinstance(target, WorkbenchPage):
                return None
            if isinstance(target, ConversationPage):
                if target.thread_id == focus.root_thread_id:
                    return None
                thread = await self._threads.get(target.thread_id)
                return "child_thread_scoped" if thread.parent_thread_id is not None else None
            if isinstance(target, FilePage):
                await self._host_files.metadata(target.path)
                return None
            if isinstance(target, ChangesPage):
                if not self.host_git_available:
                    return "host_git_unavailable"
                discovery = await self._host_git.discover(target.repository_root)
                return (
                    None
                    if (discovery.repository is not None and discovery.repository.root == target.repository_root)
                    else "host_git_not_repository"
                )
            if isinstance(target, TerminalPage):
                self._host_terminal.get(target.terminal_id)
                return None
            source = await self._configurations.current()
            if source is None:
                return "configuration_unavailable"
            if isinstance(target, ProjectPage):
                return None if target.project_id in source.projects else "project_missing"
            if isinstance(target, ResourcePage):
                resources = {
                    "model": source.models,
                    "agent": source.agents,
                    "subagent": source.subagents,
                    "harness_plugin": source.harness_plugins,
                    "environment_profile": source.environment_profiles,
                    "environment_run_extension": source.environment_run_extensions,
                    "mcp_server": source.mcp_servers,
                }
                if target.resource_kind == "content_plugin":
                    return (
                        None
                        if any(item.plugin_id == target.resource_id for item in source.content_plugins)
                        else "resource_missing"
                    )
                if (
                    target.resource_kind == "environment_profile"
                    and built_in_environment_profile(target.resource_id) is not None
                ):
                    return None
                return None if target.resource_id in resources[target.resource_kind] else "resource_missing"
            return "page_unavailable"
        except HarnessUiError as exc:
            return exc.code

    async def list_unsent_drafts(self) -> tuple[DraftSummary, ...]:
        """Discover saved shared input without joining editors or reading text."""
        async with self._operation():
            return tuple(
                DraftSummary(thread_id=thread_id, draft_id=draft_id, unsent_since=since)
                for thread_id, draft_id, since in await self._store.drafts.unsent()
            )

    @asynccontextmanager
    async def _new_draft_lock(self, draft_id: str) -> AsyncGenerator[None]:
        entry = self._new_draft_locks.get(draft_id)
        if entry is None:
            entry = self._new_draft_locks[draft_id] = _NewDraftLock()
        entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            # Keep the same lock while any holder or waiter still references it.
            entry.users -= 1
            if entry.users == 0 and self._new_draft_locks.get(draft_id) is entry:
                del self._new_draft_locks[draft_id]

    @staticmethod
    def _new_draft_detail(row: Any) -> NewDraftDetail:
        from a13n_harness_ui.acp_sessions import AcpOptionSelection

        defaults = (
            NewThreadDefaults.model_validate_json(row.defaults_json) if row.defaults_json else NewThreadDefaults()
        )
        acp_options = AcpOptionSelection.model_validate_json(row.acp_options_json) if row.acp_options_json else None
        return NewDraftDetail(
            draft_id=row.draft_id,
            defaults=defaults,
            config_version=row.config_version,
            coordinator=row.coordinator,
            coordinator_thread_id=row.coordinator_thread_id,
            acp_options=acp_options,
            preview_text=row.preview_text,
            attachment_count=row.attachment_count,
            unsent_since=row.unsent_since,
            converted_thread_id=row.converted_thread_id,
            conversion_source_id=row.conversion_source_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def list_new_drafts(self) -> tuple[NewDraftSummary, ...]:
        """List active unconverted nonempty pre-Thread drafts without loading full CRDT payloads."""
        async with self._operation():
            return tuple(
                NewDraftSummary(
                    draft_id=row.draft_id,
                    project_id=row.project_id,
                    coordinator=row.coordinator,
                    coordinator_thread_id=row.coordinator_thread_id,
                    config_version=row.config_version,
                    preview_text=row.preview_text,
                    attachment_count=row.attachment_count,
                    unsent_since=row.unsent_since,
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                )
                for row in await self._store.new_drafts.list_active()
            )

    async def create_new_draft(self, command: NewDraftCreate) -> tuple[NewDraftDetail, bool]:
        """Materialize a pre-Thread draft idempotently by draft_id."""
        from a13n_harness_ui.storage.drafts import StoredNewDraft

        async with self._operation():
            draft_id = command.draft_id or f"draft_{uuid4().hex}"
            async with self._new_draft_lock(draft_id):
                doc_bytes, options_bytes, preview_text, attachment_count, nonempty = initial_new_draft_documents(
                    command.update_base64, command.options_update_base64
                )
                now = datetime.now(UTC)
                coordinator = False if command.coordinator_thread_id is not None else command.coordinator
                row, created = await self._store.new_drafts.create(
                    StoredNewDraft(
                        draft_id=draft_id,
                        document_update=doc_bytes,
                        options_update=options_bytes,
                        defaults_json=command.defaults.model_dump_json(exclude_unset=True),
                        config_version=1,
                        coordinator=coordinator,
                        coordinator_thread_id=command.coordinator_thread_id,
                        acp_options_json=(
                            command.acp_options.model_dump_json() if command.acp_options is not None else None
                        ),
                        preview_text=preview_text,
                        attachment_count=attachment_count,
                        unsent_since=now if nonempty else None,
                        converted_thread_id=None,
                        converted_at=None,
                        discarded_at=None,
                        conversion_source_id=None,
                        created_at=now,
                        updated_at=now,
                    )
                )
                if row.discarded_at is not None:
                    raise AppStateError("This draft was discarded.", code="draft_discarded")
                if created and nonempty:
                    await self._summary_hub.publish(kind="draft", draft_id=draft_id)
                return self._new_draft_detail(row), created

    async def get_new_draft(self, draft_id: str) -> NewDraftDetail:
        from a13n_harness_ui.storage.drafts import DRAFT_RETENTION

        async with self._operation():
            row = await self._store.new_drafts.get(draft_id)
            if row is None or row.discarded_at is not None:
                raise AppStateError("Draft not found.", code="draft_missing")
            if (
                row.converted_thread_id is None
                and draft_id not in self._new_shared_drafts
                and row.updated_at < datetime.now(UTC) - DRAFT_RETENTION
            ):
                raise AppStateError("Draft not found.", code="draft_missing")
            return self._new_draft_detail(row)

    async def update_new_draft(self, draft_id: str, patch: NewDraftPatch) -> NewDraftDetail:
        async with self._operation(), self._new_draft_lock(draft_id):
            fields = patch.model_fields_set
            kwargs: dict[str, Any] = {}
            if "defaults" in fields:
                if patch.defaults is None:
                    raise ValueError("Draft defaults cannot be null.")
                kwargs["defaults_json"] = patch.defaults.model_dump_json(exclude_unset=True)
            if "coordinator_thread_id" in fields:
                kwargs["coordinator_thread_id"] = patch.coordinator_thread_id
                if patch.coordinator_thread_id is not None:
                    kwargs["coordinator"] = False
            if "coordinator" in fields and "coordinator" not in kwargs:
                if patch.coordinator is None:
                    raise ValueError("Coordinator choice cannot be null.")
                kwargs["coordinator"] = patch.coordinator
            if "acp_options" in fields:
                kwargs["acp_options_json"] = (
                    patch.acp_options.model_dump_json() if patch.acp_options is not None else None
                )
            row = await self._store.new_drafts.update_config(
                draft_id,
                expected_version=patch.expected_version,
                updated_at=datetime.now(UTC),
                **kwargs,
            )
            await self._summary_hub.publish(kind="draft", draft_id=draft_id)
            return self._new_draft_detail(row)

    async def discard_new_draft(self, draft_id: str) -> None:
        async with self._operation(), self._new_draft_lock(draft_id):
            async with self._shared_drafts_lock, AsyncExitStack() as locks:
                draft = self._new_shared_drafts.get(draft_id)
                if draft is not None:
                    await locks.enter_async_context(draft._lock)
                outcome = await self._store.new_drafts.delete_unconverted(draft_id)
                if outcome == "promoted":
                    raise AppStateError("This draft has already been sent.", code="draft_already_promoted")
                if draft is not None:
                    draft.close()
                    self._new_shared_drafts.pop(draft_id, None)
                self._new_draft_summary_state.pop(draft_id, None)
            await self._draft_files.remove(draft_id)
            if outcome == "deleted":
                await self._summary_hub.publish(kind="draft", draft_id=draft_id)

    async def stage_new_draft_attachment(self, draft_id: str, upload: AttachmentUpload) -> ThreadAttachment:
        async with self._operation(), self._new_draft_lock(draft_id):
            row = await self._store.new_drafts.get(draft_id)
            if row is None or row.discarded_at is not None:
                raise AppStateError("Draft not found.", code="draft_missing")
            if row.converted_thread_id is not None:
                raise AppStateError("This draft has already been sent.", code="draft_already_promoted")
            return await self._draft_files.stage(draft_id, upload)

    async def read_new_draft_attachment(self, draft_id: str, attachment_id: str) -> tuple[ThreadAttachment, bytes]:
        async with self._operation():
            row = await self._store.new_drafts.get(draft_id)
            if row is None or row.discarded_at is not None:
                raise AppStateError("Draft not found.", code="draft_missing")
            if row.converted_thread_id is not None:
                try:
                    return await self._thread_files.read(row.converted_thread_id, attachment_id)
                except ValueError:
                    pass
            return await self._draft_files.read(draft_id, attachment_id)

    @asynccontextmanager
    async def new_draft_editor(self, draft_id: str) -> AsyncGenerator[tuple[SharedDraft, str]]:
        draft: SharedDraft | None = None
        participant: str | None = None
        ephemeral = False
        try:
            async with self._operation(), self._new_draft_lock(draft_id), self._shared_drafts_lock:
                draft, ephemeral = await self._load_new_shared_draft(draft_id)
                async with draft._lock:
                    participant = draft.attach()
            yield draft, participant
        finally:
            if draft is not None and participant is not None:
                draft.detach(participant)
                if (
                    not ephemeral
                    and not draft.closed
                    and not draft.participants
                    and draft.unsent_since is None
                    and self._background_tasks is not None
                ):
                    self._background_tasks.start_soon(self._cleanup_empty_new_draft, draft_id)

    async def _load_new_shared_draft(self, draft_id: str) -> tuple[SharedDraft, bool]:
        from a13n_harness_ui.storage.drafts import DRAFT_RETENTION, StoredDraft

        row = await self._store.new_drafts.get(draft_id)
        if row is None or row.discarded_at is not None:
            raise AppStateError("Draft not found.", code="draft_missing")
        if row.converted_thread_id is not None:
            redirect = SharedDraft(
                thread_id=draft_id,
                stored=StoredDraft(
                    thread_id=draft_id,
                    draft_id=draft_id,
                    document_update=row.document_update,
                    options_update=row.options_update,
                    unsent_since=None,
                    updated_at=row.updated_at,
                ),
            )
            redirect.close(converted_thread_id=row.converted_thread_id)
            return redirect, True
        if draft_id not in self._new_shared_drafts:
            if row.updated_at < datetime.now(UTC) - DRAFT_RETENTION:
                raise AppStateError("Draft not found.", code="draft_missing")
            await self._draft_files.touch(draft_id)
            stored = StoredDraft(
                thread_id=draft_id,
                draft_id=draft_id,
                document_update=row.document_update,
                options_update=row.options_update,
                unsent_since=row.unsent_since,
                updated_at=row.updated_at,
            )

            async def persist_new(value: StoredDraft) -> None:
                doc = composer_document()
                doc.apply_update(value.document_update)
                preview_text, attachment_count = composer_preview(doc)
                await self._store.new_drafts.save_content(
                    draft_id,
                    document_update=value.document_update,
                    options_update=value.options_update,
                    preview_text=preview_text,
                    attachment_count=attachment_count,
                    unsent_since=value.unsent_since,
                    updated_at=value.updated_at,
                )
                self._new_draft_summary_state[draft_id] = (
                    preview_text,
                    attachment_count,
                    value.unsent_since is not None,
                )

            try:
                draft = SharedDraft(thread_id=draft_id, stored=stored, persist=persist_new)
            except ValueError as exc:
                raise StoreIntegrityError(
                    "Couldn't restore this saved draft. Its stored input was preserved.",
                    code="draft_restore_failed",
                ) from exc
            self._new_shared_drafts[draft_id] = draft
            self._new_draft_summary_state[draft_id] = (
                row.preview_text,
                row.attachment_count,
                row.unsent_since is not None,
            )
        return self._new_shared_drafts[draft_id], False

    async def edit_new_draft(self, draft_id: str, participant: str, command: DraftCommand) -> None:
        async with self._operation():
            draft = self._new_shared_drafts.get(draft_id)
            if draft is None:
                raise AppStateError("The shared draft instance changed.", code="draft_instance_conflict")
            before_summary = self._new_draft_summary_state.get(draft_id)

            async def validate(attachments: tuple[str, ...]) -> None:
                await self._draft_files.validate_attachments(draft_id, attachments)

            membership_changed = await draft.command(participant, command, validate, edit_options=True)
            after_summary = self._new_draft_summary_state.get(draft_id)
            if membership_changed or before_summary != after_summary:
                await self._summary_hub.publish(kind="draft", draft_id=draft_id)

    async def _cleanup_empty_new_draft(self, draft_id: str) -> None:
        await sleep(self._empty_draft_grace_seconds)
        try:
            async with self._operation(), self._new_draft_lock(draft_id):
                async with self._shared_drafts_lock, AsyncExitStack() as locks:
                    live = self._new_shared_drafts.get(draft_id)
                    if live is not None:
                        await locks.enter_async_context(live._lock)
                        if live.participants or live.unsent_since is not None or live.closed:
                            return
                    if not await self._store.new_drafts.delete_if_empty(draft_id):
                        return
                    if live is not None:
                        live.close()
                        self._new_shared_drafts.pop(draft_id, None)
                    self._new_draft_summary_state.pop(draft_id, None)
                await self._draft_files.remove(draft_id)
                await self._summary_hub.publish(kind="draft", draft_id=draft_id)
        except Exception:
            get_logger(__name__).debug("Skipped empty new-draft cleanup", extra={"draft_id": draft_id}, exc_info=True)

    async def promote_new_draft(self, draft_id: str, request: NewDraftPromoteRequest | None = None) -> NewDraftPromoted:
        """Atomically promote a pre-Thread draft into one Thread with its exact CRDT room and attachments."""
        from a13n_harness_ui.acp_sessions import AcpOptionSelection
        from a13n_harness_ui.storage.drafts import PromotedDraftHandoff, StoredDraft

        command = request or NewDraftPromoteRequest()
        async with self._operation(), self._new_draft_lock(draft_id):
            row = await self._store.new_drafts.get(draft_id)
            if row is None or row.discarded_at is not None:
                raise AppStateError("Draft not found.", code="draft_missing")
            if row.converted_thread_id is not None:
                return await self._promoted_new_draft(draft_id, row.converted_thread_id, row.conversion_source_id)
            if command.expected_version is not None and row.config_version != command.expected_version:
                raise StoreConflictError(
                    "Draft settings changed elsewhere. Review before sending.",
                    code="draft_config_conflict",
                )
            defaults = (
                NewThreadDefaults.model_validate_json(row.defaults_json) if row.defaults_json else NewThreadDefaults()
            )
            selected = RootThreadDefaults.from_surface(defaults)
            acp_options = AcpOptionSelection.model_validate_json(row.acp_options_json) if row.acp_options_json else None
            async with self._shared_drafts_lock:
                live = self._new_shared_drafts.get(draft_id)

            async def commit_with_snapshot(
                doc_bytes: bytes, options_bytes: bytes, unsent_since: datetime | None
            ) -> tuple[Thread, StoredDraft]:
                doc = composer_document()
                doc.apply_update(doc_bytes)
                ready_ids = composer_ready_attachment_ids(doc)

                @asynccontextmanager
                async def stage_attachments(target_thread_id: str) -> AsyncGenerator[None]:
                    try:
                        await self._thread_files.copy_attachments_from(
                            self._draft_files, draft_id, target_thread_id, ready_ids
                        )
                        yield
                    except BaseException:
                        with CancelScope(shield=True):
                            # A cancelled observer can lose the acknowledgement of a committed write.
                            if await self._store.threads.get(target_thread_id) is None:
                                await self._thread_files.remove(target_thread_id)
                        raise

                handoff = PromotedDraftHandoff(
                    draft_id=draft_id,
                    document_update=doc_bytes,
                    options_update=options_bytes,
                    unsent_since=unsent_since,
                    expected_version=row.config_version,
                    source_id=command.source_id,
                )
                thread = await self._threads.create(
                    defaults=selected,
                    acp_options=acp_options,
                    coordinator_thread_id=row.coordinator_thread_id,
                    coordinator=row.coordinator,
                    promoted_draft=handoff,
                    stage_before_commit=stage_attachments if ready_ids else None,
                )
                return thread, StoredDraft(
                    thread_id=thread.thread_id,
                    draft_id=draft_id,
                    document_update=doc_bytes,
                    options_update=options_bytes,
                    unsent_since=unsent_since,
                    updated_at=thread.created_at,
                )

            try:
                if live is not None:
                    async with live._lock:
                        thread, stored = await commit_with_snapshot(
                            live._update, live._options_update, live.unsent_since
                        )
                        live.close(converted_thread_id=thread.thread_id)
                else:
                    thread, stored = await commit_with_snapshot(
                        row.document_update, row.options_update, row.unsent_since
                    )
            except StoreConflictError as exc:
                if exc.code != "draft_already_promoted":
                    raise
                latest = await self._store.new_drafts.get(draft_id)
                if latest is None or latest.converted_thread_id is None:
                    raise
                async with self._shared_drafts_lock:
                    if live is not None:
                        async with live._lock:
                            live.close(converted_thread_id=latest.converted_thread_id)
                    self._new_shared_drafts.pop(draft_id, None)
                    self._new_draft_summary_state.pop(draft_id, None)
                return await self._promoted_new_draft(draft_id, latest.converted_thread_id, latest.conversion_source_id)

            async with self._shared_drafts_lock:
                self._new_shared_drafts.pop(draft_id, None)
                self._new_draft_summary_state.pop(draft_id, None)
                if thread.thread_id not in self._shared_drafts:
                    await self._thread_files.touch(thread.thread_id)
                    self._register_shared_draft(thread.thread_id, stored)
            await self._draft_files.remove(draft_id)
            await self._summary_hub.publish(kind="thread", thread_id=thread.thread_id)
            if row.coordinator_thread_id is not None:
                await self._summary_hub.publish(kind="thread", thread_id=row.coordinator_thread_id)
            await self._summary_hub.publish(kind="draft", draft_id=draft_id)
            return NewDraftPromoted(
                draft_id=draft_id,
                thread=await self._projections.get_thread(thread.thread_id),
                created_now=True,
                conversion_source_id=command.source_id,
            )

    async def _promoted_new_draft(self, draft_id: str, thread_id: str, source_id: str | None) -> NewDraftPromoted:
        try:
            thread = await self._projections.get_thread(thread_id)
        except ThreadError as exc:
            if exc.code == "thread_missing":
                raise AppStateError(
                    "The chat created from this draft was deleted.", code="draft_promoted_thread_deleted"
                ) from exc
            raise
        return NewDraftPromoted(draft_id=draft_id, thread=thread, created_now=False, conversion_source_id=source_id)

    async def shared_draft(self, thread_id: str) -> SharedDraft:
        async with self._operation(), self._shared_drafts_lock:
            return await self._load_shared_draft(thread_id)

    @asynccontextmanager
    async def shared_draft_editor(self, thread_id: str) -> AsyncGenerator[tuple[SharedDraft, str]]:
        draft: SharedDraft | None = None
        participant: str | None = None
        try:
            async with self._operation(), self._shared_drafts_lock:
                draft = await self._load_shared_draft(thread_id)
                participant = draft.attach()
            yield draft, participant
        finally:
            if draft is not None and participant is not None:
                draft.detach(participant)

    async def _load_shared_draft(self, thread_id: str) -> SharedDraft:
        """Load under the draft lock; editor registration shares its prune boundary."""
        if thread_id == BOT_THREAD_ID:
            self.bot()
            thread = await self._threads.bot_thread()
        else:
            thread = await self._threads.require_interactive(thread_id)
        if thread.parent_thread_id is not None:
            raise AppStateError("Shared drafts require a root Thread.", code="child_thread_scoped")
        await self._thread_files.touch(thread_id)
        if (draft := self._shared_drafts.get(thread_id)) is None:
            draft = self._register_shared_draft(thread_id, await self._retained_shared_draft(thread_id))
        return draft

    async def _retained_shared_draft(self, thread_id: str) -> StoredDraft | None:
        from a13n_harness_ui.storage.drafts import DRAFT_RETENTION

        stored = await self._store.drafts.get(thread_id)
        if stored is not None and (
            stored.unsent_since is not None or stored.updated_at >= datetime.now(UTC) - DRAFT_RETENTION
        ):
            return stored
        return None

    def _register_shared_draft(self, thread_id: str, stored: StoredDraft | None) -> SharedDraft:
        try:
            draft = SharedDraft(thread_id=thread_id, stored=stored, persist=self._store.drafts.save)
        except ValueError as exc:
            raise StoreIntegrityError(
                "Couldn't restore this saved composer. Its stored input was preserved; repair the saved draft before reconnecting.",
                code="draft_restore_failed",
            ) from exc
        self._shared_drafts[thread_id] = draft
        return draft

    async def edit_shared_draft(
        self, thread_id: str, participant: str, command: DraftCommand, *, edit_options: bool = True
    ) -> None:
        async with self._operation():
            # Joining establishes the immutable root/interactive scope and holds
            # Thread files until App close. Commands must belong to that room;
            # do not repeat database reads and scratch touches on every edit.
            draft = self._shared_drafts.get(thread_id)
            if draft is None:
                raise AppStateError("The shared draft instance changed.", code="draft_instance_conflict")

            async def validate(attachments: tuple[str, ...]) -> None:
                await self._thread_files.validate_attachments(thread_id, attachments)

            if await draft.command(participant, command, validate, edit_options=edit_options):
                await self._summary_hub.publish(kind="draft", thread_id=thread_id)

    async def submit_bot_input(self, command: BotSubmit, *, draft: DraftCapture | None = None) -> BotInput:
        """Admit Bot input and consume only its synchronized shared-draft capture."""
        async with self._operation():
            bot = self.bot()
            prepared = await self._prepare_draft_clear(BOT_THREAD_ID, draft)
            accepted = await bot.submit(command)
            await self._clear_submitted_draft(BOT_THREAD_ID, prepared)
            return accepted

    async def _prepare_draft_clear(
        self, thread_id: str, capture: DraftCapture | None, *, reset_mode: bool = False
    ) -> tuple[SharedDraft, tuple[bytes, bytes | None]] | None:
        if capture is None:
            return None
        draft = self._shared_drafts.get(thread_id)
        if draft is None:
            async with self._shared_drafts_lock:
                draft = self._shared_drafts.get(thread_id)
                if draft is None:
                    stored = await self._retained_shared_draft(thread_id)
                    if stored is None or stored.draft_id != capture.draft_id:
                        raise AppStateError("The shared draft instance changed.", code="draft_instance_conflict")
                    await self._thread_files.touch(thread_id)
                    draft = self._register_shared_draft(thread_id, stored)
        if len(draft._update) + len(capture.update_base64) > 16384:
            cleared = await to_thread.run_sync(partial(draft.prepare_clear, capture, reset_mode=reset_mode))
        else:
            cleared = draft.prepare_clear(capture, reset_mode=reset_mode)
        return draft, cleared

    async def _clear_submitted_draft(
        self, thread_id: str, prepared: tuple[SharedDraft, tuple[bytes, bytes | None]] | None
    ) -> None:
        if prepared is None:
            return
        draft, update = prepared
        # Admission already succeeded. Finish its draft cleanup even if the
        # initiating request disappears, without shielding admission itself.
        with CancelScope(shield=True):
            try:
                if await draft.clear(update):
                    await self._summary_hub.publish(kind="draft", thread_id=thread_id)
            except (HarnessUiError, ValueError) as exc:
                # Do not turn known admission into rejection: a caller could
                # otherwise retry input which is already executing.
                get_logger(__name__).warning(
                    "Accepted input draft cleanup failed",
                    extra={"thread_id": thread_id, "error_type": type(exc).__name__},
                )

    @property
    def host_terminal_available(self) -> bool:
        return self._host_terminal.available

    @property
    def browser_available(self) -> bool:
        return self._browsers is not None and self._browsers.available

    def browsers(self) -> HostBrowsers:
        if self._browsers is None or not self._browsers.available:
            raise HarnessUiError("Enable WebUI Host computer sharing to use the browser.", code="browser_disabled")
        return self._browsers

    async def browser_runtime(self) -> BrowserRuntimeState:
        async with self._operation():
            if self._browsers is None:
                return BrowserRuntimeState(error="Host browser is unavailable.")
            return await self._browser_runtime_state(self._browsers)

    async def _browser_runtime_state(self, browsers: HostBrowsers) -> BrowserRuntimeState:
        state = browsers.runtime_state()
        saved = await self._configurations.current()
        return state.model_copy(
            update={
                "restart_required": saved is not None and saved.document.browser != browsers.configuration,
            }
        )

    async def prepare_browser(self) -> BrowserRuntimeState:
        async with self._operation():
            browsers = self.browsers()
            await browsers.prepare(retry=True)
            return await self._browser_runtime_state(browsers)

    async def browser_state(self, thread_id: str) -> BrowserState:
        async with self._operation():
            await self.browsers().authorize(thread_id)
            return self.browsers().state(thread_id)

    async def scan_browser_executables(self) -> BrowserScan:
        async with self._operation():
            self.browsers()
            return await scan_browsers()

    async def check_browser_configuration(self, configuration: BrowserConfiguration) -> BrowserSetup:
        async with self._operation():
            return await self.browsers().inspect(configuration)

    async def open_macos_browser_settings(self) -> None:
        async with self._operation():
            await self.browsers().open_macos_settings()

    async def browser_access(self, thread_id: str, request: BrowserAccessRequest) -> BrowserAccess:
        async with self._operation():
            return await self.browsers().access(thread_id, request)

    async def renew_browser_control(self, thread_id: str, request: BrowserAccessRequest) -> BrowserState:
        async with self._operation():
            return await self.browsers().renew_control(thread_id, request)

    async def start_browser(self, thread_id: str) -> BrowserState:
        async with self._operation():
            return await self.browsers().open(thread_id)

    async def reset_browser(self, thread_id: str, command: BrowserCommand) -> BrowserState:
        async with self._operation():
            return await self.browsers().reset(thread_id, command.session_id)

    async def change_browser_geometry(self, thread_id: str, request: BrowserGeometryRequest) -> BrowserGeometryChange:
        async with self._operation():
            return await self.browsers().change_geometry(thread_id, request)

    async def close_browser_pages(self, thread_id: str, command: BrowserCommand) -> BrowserState:
        async with self._operation():
            return await self.browsers().close_pages(thread_id, command.session_id)

    async def control_browser(self, thread_id: str, command: BrowserCommand, *, human: bool) -> BrowserControl:
        async with self._operation():
            return await self.browsers().control(
                thread_id,
                command.session_id,
                human=human,
                episode=command.control_episode if isinstance(command, BrowserHandbackRequest) else None,
            )

    async def create_host_terminal(self, request: TerminalCreate) -> TerminalView:
        async with self._operation():
            if request.project_id is not None:
                source = await self._configurations.current()
                if source is None or request.project_id not in source.projects:
                    raise HarnessUiError("Project does not exist.", code="project_not_found")
            return await self._host_terminal.create(request)

    async def list_host_terminals(self) -> tuple[TerminalView, ...]:
        async with self._operation():
            return self._host_terminal.list()

    def host_terminal(self, terminal_id: str) -> TerminalSession:
        self._require_ready()
        return self._host_terminal.get(terminal_id)

    async def close_host_terminal(self, terminal_id: str) -> TerminalView:
        async with self._operation():
            return await self._host_terminal.remove(terminal_id)

    @property
    def shares_computer(self) -> bool:
        return self._host_files.enabled

    def require_host_files(self) -> None:
        self._host_files.require_enabled()

    async def host_file_metadata(self, path: str) -> FileEntry:
        async with self._operation():
            return await self._host_files.metadata(path)

    async def browse_host_files(
        self, path: str, *, offset: int = 0, limit: int = 200, revision: str | None = None
    ) -> DirectoryPage:
        async with self._operation():
            return await self._host_files.browse(path, offset=offset, limit=limit, revision=revision)

    async def host_file_info(self, request: FileReadRequest) -> FileInfo:
        async with self._operation():
            return await self._host_files.info(request)

    async def read_host_file(self, request: FileReadRequest) -> FileText:
        async with self._operation():
            return await self._host_files.read_text(request)

    async def open_host_file_stream(self, request: FileReadRequest) -> FileStream:
        opened: FileStream | None = None
        try:
            async with self._operation():
                opened = await self._host_files.open_stream(request)
            return opened
        except BaseException:
            if opened is not None:
                await opened.close()
            raise

    async def read_host_file_stream(self, opened: FileStream, offset: int, size: int) -> bytes:
        async with self._operation():
            return await self._host_files.read_stream(opened, offset, size)

    async def upload_host_file(self, path: str, data: bytes, *, expected_revision: str | None = None) -> FileEntry:
        async with self._operation():
            return await self._host_files.write(path, data, expected_revision=expected_revision)

    async def move_host_file(self, request: FileMoveRequest) -> FileEntry:
        async with self._operation():
            return await self._host_files.move(request)

    async def delete_host_file(self, request: FileDeleteRequest) -> FileDeletion:
        async with self._operation():
            return await self._host_files.delete(request)

    async def capture_host_file(self, *, thread_id: str, request: FileCaptureRequest) -> FileCapture:
        async with self._operation():
            self.require_host_files()
            await self._threads.require_interactive(thread_id)
            selected = await self._host_files.capture(request)
            attachment = await self._thread_files.stage(
                thread_id,
                AttachmentUpload(
                    name=Path(selected.source.path).name,
                    data=selected.data,
                    media_type="application/octet-stream",
                    source=selected.source,
                ),
            )
            return FileCapture(attachment=attachment, prompt_text=context_text(selected.source, selected.data))

    @property
    def host_git_available(self) -> bool:
        return self._host_git.available

    def require_host_git(self) -> None:
        self._host_git.require_enabled()

    async def discover_host_repository(self, path: str) -> GitDiscovery:
        async with self._operation():
            return await self._host_git.discover(path)

    async def host_git_status(
        self,
        path: str,
        *,
        include_ignored: bool = False,
        offset: int = 0,
        limit: int = 200,
        expected_revision: str | None = None,
        thread_id: str | None = None,
    ) -> GitStatus:
        async with self._operation():
            status = await self._host_git.status(
                path, include_ignored=include_ignored, offset=offset, limit=limit, expected_revision=expected_revision
            )
            if thread_id is not None and offset == 0:
                thread = await self._store.threads.get(thread_id)
                if thread is not None and not thread.hidden:
                    await self._thread_links.observe_branch(thread, status.repository)
            return status

    async def read_host_git_diff(self, request: GitDiffRequest) -> GitDiff:
        async with self._operation():
            return await self._host_git.diff(request)

    async def capture_host_git_diff(self, *, thread_id: str, request: GitCaptureRequest) -> FileCapture:
        async with self._operation():
            self.require_host_git()
            await self._threads.require_interactive(thread_id)
            selected = await self._host_git.capture(request)
            attachment = await self._thread_files.stage(
                thread_id,
                AttachmentUpload(
                    name=f"{Path(selected.source.path).name}.diff",
                    data=selected.data,
                    media_type="text/plain",
                    source=selected.source,
                ),
            )
            return FileCapture(attachment=attachment, prompt_text=context_text(selected.source, selected.data))

    async def stage_thread_attachment(self, *, thread_id: str, upload: AttachmentUpload) -> ThreadAttachment:
        async with self._operation():
            if thread_id == BOT_THREAD_ID:
                await self._threads.bot_thread()
            await self._threads.require_interactive(thread_id)
            return await self._thread_files.stage(thread_id, upload)

    async def read_thread_attachment(self, *, thread_id: str, attachment_id: str) -> tuple[ThreadAttachment, bytes]:
        async with self._operation():
            await self._threads.get(thread_id)
            return await self._thread_files.read(thread_id, attachment_id)

    async def prune_thread_files(self) -> tuple[str, ...]:
        async with self._operation():
            removed = await self._prune_scratch()
            await self._prune_draft_scratch()
            return removed

    async def _prune_scratch(self) -> tuple[str, ...]:
        retained = (
            frozenset(thread_id for thread_id, _, _ in await self._store.drafts.unsent())
            | frozenset(await self._root_runs.active_thread_ids())
            | await self._subagent_operator.active_thread_ids()
            | frozenset(record.thread_id for record in self._tool_executions.runtime.active)
            | frozenset(thread_id for thread_id, draft in self._shared_drafts.items() if draft.participants)
        )
        return await self._thread_files.prune(retained=retained)

    async def _prune_draft_scratch(self) -> tuple[str, ...]:
        retained_drafts = frozenset(await self._store.new_drafts.active_ids()) | frozenset(
            draft_id for draft_id, draft in self._new_shared_drafts.items() if draft.participants
        )
        return await self._draft_files.prune(retained=retained_drafts)

    async def _prune_drafts(self) -> None:
        async with self._shared_drafts_lock:
            active = tuple(thread_id for thread_id, draft in self._shared_drafts.items() if draft.participants)
            for thread_id in await self._store.drafts.prune(active=active):
                if (draft := self._shared_drafts.pop(thread_id, None)) is not None:
                    draft.close()
                await self._summary_hub.publish(kind="draft", thread_id=thread_id)
            active_new = tuple(draft_id for draft_id, draft in self._new_shared_drafts.items() if draft.participants)
            removed_new = await self._store.new_drafts.prune(active=active_new)
            for draft_id in removed_new:
                if (draft := self._new_shared_drafts.pop(draft_id, None)) is not None:
                    draft.close()
                self._new_draft_summary_state.pop(draft_id, None)
        for draft_id in removed_new:
            await self._draft_files.remove(draft_id)
            await self._summary_hub.publish(kind="draft", draft_id=draft_id)

    async def _maintain_read_models(self) -> None:
        try:
            await self._store.repair_usage_models()
        except Exception as exc:
            get_logger(__name__).warning(
                "Historical usage model lookup failed", extra={"error_type": type(exc).__name__}
            )
        try:
            await self._store.refresh_object_count()
        except Exception as exc:
            get_logger(__name__).warning("Initial object count scan failed", extra={"error_type": type(exc).__name__})
        while True:
            try:
                repaired = await self._store.repair_read_models()
                for thread_id in repaired:
                    await self._summary_hub.publish(kind="thread", thread_id=thread_id)
                    await self._summary_hub.publish(
                        kind="thread_work", thread_id=thread_id, work_sections=("tasks", "notes")
                    )
            except Exception as exc:
                # Query maintenance is repairable, not an App-lifetime task.
                get_logger(__name__).warning("Read model maintenance failed", extra={"error_type": type(exc).__name__})
            await sleep(30)

    async def _migrate_display_sidecars(self) -> None:
        reader = self._store.display_reader

        async def migrate(slot: int) -> None:
            while True:
                try:
                    if await reader.migrate_next(slot):
                        continue
                except Exception as exc:
                    get_logger(__name__).warning("Display migration failed", extra={"error_type": type(exc).__name__})
                await reader.wait_for_migration(30)

        # Reserve capacity for interaction and cap simultaneous decoded histories.
        async with create_task_group() as workers:
            for slot in range(max(1, min(6, (os.process_cpu_count() or 1) - 2))):
                workers.start_soon(migrate, slot)

    async def _prune_storage(self) -> None:
        """Independent maintenance failures never cancel the App's task group."""
        for kind, prune in (
            ("locks", self._store.locks.prune),
            ("thread_retention", self._prune_thread_retention),
            ("deleted_thread_files", self._retry_deleted_thread_files),
            ("subagent_detail", self._prune_subagent_detail),
            ("draft", self._prune_drafts),
            ("scratch", self._prune_scratch),
            ("draft_scratch", self._prune_draft_scratch),
            ("object_library", self._prune_object_library),
            ("compaction", self._prune_compactions),
            ("checkpoint", self._store.checkpoints.prune),
            ("display_sidecar", self._store.display_index.prune),
            ("metadata_vacuum", self._store.vacuum_metadata),
            ("tool_execution", partial(self._store.tool_executions.prune, limit=500)),
            ("object_count", self._store.refresh_object_count),
        ):
            try:
                await prune()
            except Exception as exc:
                get_logger(__name__).warning(
                    "Storage pruning failed", extra={"kind": kind, "error_type": type(exc).__name__}
                )

    async def _prune_subagent_detail(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 30
        while loop.time() < deadline:
            await self._prune_subagent_detail_batch()
            if not self._store.child_detail_expiry.has_backlog:
                break

    async def _prune_subagent_detail_batch(self) -> None:
        expiry = self._store.child_detail_expiry
        cutoff, prepared = await expiry.prepare(self._settings.storage.subagent_detail_retention_days)
        if not prepared:
            return
        roots = {item.outcome.root_thread_id for item in prepared}
        idle = set()
        # Reuse root admission and child settlement fences only for the short
        # writer phase. Immutable checkpoint reads and publication are above.
        async with AsyncExitStack() as stack:
            for root in sorted(roots):
                if self._root_runs.busy_thread_ids((root,), include_admission=True):
                    continue
                try:
                    await stack.enter_async_context(self._root_runs.require_inactive(root, clear_interaction=False))
                except RunCoordinationError as exc:
                    if exc.code != "thread_run_active":
                        raise
                else:
                    idle.add(root)
            selected = tuple(item for item in prepared if item.outcome.root_thread_id in idle)
            if selected:
                async with self._subagent_operator.guard_execution_admission() as active:
                    await expiry.commit(cutoff, selected, active=active, busy=self._tool_executions.busy_thread_ids())

    async def _prune_object_library(self) -> None:
        from a13n_harness_ui.object_store import prune

        async def exists(thread_id: str) -> bool:
            return await self._store.threads.get(thread_id) is not None

        await prune(self._store.layout.root, self._settings.storage.object_store, exists=exists)

    async def _prune_compactions(self) -> None:
        if self._compaction is not None:
            await self._compaction.prune(self._settings.storage.compaction_retention_seconds)

    async def _prune_storage_periodically(self) -> None:
        while True:
            await self._prune_storage()
            while self._store.locks.has_backlog:
                await sleep(_LOCK_BACKLOG_INTERVAL_SECONDS)
                try:
                    await self._store.locks.prune()
                except Exception as exc:
                    get_logger(__name__).warning(
                        "Storage pruning failed", extra={"kind": "locks", "error_type": type(exc).__name__}
                    )
                    break
            await sleep(3600)

    async def _prepare_input(
        self, thread_id: str, prompt: RunInputValue | ComposerInput, attachment_ids: tuple[str, ...]
    ) -> RunInputValue:
        uploads = prompt.attachments if isinstance(prompt, ComposerInput) else ()
        references = prompt.attachment_ids if isinstance(prompt, ComposerInput) else ()
        if len(uploads) + len(references) + len(attachment_ids) > MAX_ATTACHMENTS:
            raise ValueError("An input supports up to eight attachments.")
        resolved = [await self._thread_files.read(thread_id, item) for item in references]
        attachments = [await self._thread_files.read(thread_id, item) for item in attachment_ids]
        if (
            sum(len(item.data) for item in uploads) + sum(item.size for item, _ in (*resolved, *attachments))
            > MAX_INPUT_BYTES
        ):
            raise ValueError("An input supports up to 20 MiB of attachments.")
        parts: list[UserContent | ContentItem] = []
        if isinstance(prompt, ComposerInput):
            if not prompt.text.strip() and not uploads and not resolved and not attachments:
                raise ValueError("A root message must not be blank.")
            source_id = prompt.source_id or f"input_{uuid4().hex}"
            selected = iter(resolved)
            for index, part in enumerate(prompt.parts):
                if isinstance(part, str):
                    if part:
                        parts.append(
                            TextContent(
                                part, metadata={"source_id": source_id, "harness_ui": {"composer": {"index": index}}}
                            )
                        )
                elif isinstance(part, ComposerAttachmentReference):
                    item, data = next(selected)
                    parts.extend(
                        await self._attachment_input(
                            thread_id, item, data, source_id=source_id, index=index, label=part.label
                        )
                    )
                else:
                    item = await self._thread_files.stage(thread_id, part.upload)
                    parts.extend(
                        await self._attachment_input(
                            thread_id, item, part.upload.data, source_id=source_id, index=index, label=part.label
                        )
                    )
        else:
            parts.extend([prompt] if isinstance(prompt, str) else prompt)
        for item, data in attachments:
            parts.extend(await self._attachment_input(thread_id, item, data))
        await self._thread_files.touch(thread_id)
        return detach_input(tuple(parts))

    async def _attachment_input(
        self,
        thread_id: str,
        item: ThreadAttachment,
        data: bytes,
        *,
        source_id: str | None = None,
        index: int = 0,
        label: str | None = None,
    ) -> list[UserContent | ContentItem]:
        # Retain before admission, so accepted input never references draft scratch.
        await self._thread_files.retain(thread_id, item.attachment_id)
        path = item.relative_path
        namespace: dict[str, Any] = {"attachment": item.model_dump(), "mount": "thread-files", "path": path}
        metadata: dict[str, Any] = {"harness_ui": namespace}
        if source_id is not None:
            metadata["source_id"] = source_id
            namespace["composer"] = {"index": index, "label": label or item.name}
        source_description = "" if item.source is None else f" Selected Host source: {item.source.model_dump_json()}."
        is_media = item.media_type.startswith(("image/", "audio/"))
        # The model sees the label beside the real image; display metadata alone
        # cannot teach the model what the user's 'image#2' refers to.
        name = f"{label} ({item.name!r})" if label else repr(item.name)
        description_metadata = {**metadata, "display": False} if source_id and is_media else metadata
        parts: list[UserContent | ContentItem] = [
            TextContent(
                f"Attachment {name} ({item.media_type}): alias=thread-files, "
                f"path={(self._thread_files.directory(thread_id) / path).as_posix()}.{source_description}",
                metadata=description_metadata,
            )
        ]
        if item.source is not None:
            captured_text = context_text(item.source, data)
            if captured_text is not None:
                captured_metadata = {
                    **metadata,
                    "harness_ui": {**namespace, "captured_source_text": True},
                    **({"display": False} if source_id else {}),
                }
                parts.append(TextContent(captured_text, metadata=captured_metadata))
        if is_media:
            parts.append(
                ContentItem(
                    BinaryContent(data=data, media_type=item.media_type), ContentMetadata.model_validate(metadata)
                )
            )
        return parts

    async def set_thread_external_context(self, *, thread_id: str, context: ExternalContext) -> None:
        """Replace durable business context for future Runs, including async wakes.

        Existing Runs retain their admitted snapshot. This trusted integration API
        does not alter Thread configuration, credentials or authorization.
        """
        context = context.model_copy(deep=True)
        async with self._operation():
            await self._threads.get(thread_id)
            await self._store.threads.replace_external_context(thread_id, context)

    async def _prepare_user_input(
        self,
        thread_id: str,
        prompt: RunInputValue | ComposerInput,
        *,
        attachment_ids: tuple[str, ...] = (),
        skill_references: tuple[SkillReference, ...] = (),
        environment: EnvironmentSelectionPatch | None = None,
        mutation: ThreadConfigurationMutation | None = None,
    ) -> RunInputValue:
        if not skill_references:
            return await self._prepare_input(thread_id, prompt, attachment_ids)
        catalog = await self._terminal_projections.skill_catalog(
            thread_id=thread_id, environment=environment, mutation=mutation
        )
        selected = self._terminal_projections.validate_references_against(catalog, skill_references)
        prepared = await self._prepare_input(thread_id, prompt, attachment_ids)
        return prepare_skill_input(prepared, catalog, selected)

    async def submit_thread(
        self,
        *,
        thread_id: str,
        prompt: RunInputValue | ComposerInput,
        attachment_ids: tuple[str, ...] = (),
        mutation: ThreadConfigurationMutation | None = None,
        model_overrides: RunModelOverrides | None = None,
        skill_references: tuple[SkillReference, ...] = (),
        input_surface: Literal["tui", "webui"] | None = None,
        ingress: AppIngress | None = None,
        environment: EnvironmentSelectionPatch | None = None,
        mode: GoalMode | Literal["worktree"] = "normal",
        app_context: tuple[AppContextReference, ...] = (),
        mcp_app_view: AppView | None = None,
        draft: DraftCapture | None = None,
    ) -> RootRunReceipt:
        """Submit a user turn and return its process-local admission receipt."""
        return await self._submit_thread(
            thread_id=thread_id,
            prompt=prompt,
            attachment_ids=attachment_ids,
            mutation=mutation,
            model_overrides=model_overrides,
            skill_references=skill_references,
            input_surface=input_surface,
            ingress=ingress,
            environment=environment,
            mode=mode,
            app_context=app_context,
            mcp_app_view=mcp_app_view,
            draft=draft,
        )

    async def retry_pending_prompt(self, thread_id: str, *, retry_of: str, source_id: str | None) -> RootRunReceipt:
        async with self._operation():
            thread = await self._threads.require_interactive(thread_id)
            pending = await self._store.threads.get_pending_prompt(thread_id)
            context_id = thread.continuation.logical_digest if thread.continuation is not None else None
            if (
                pending is None
                or pending.execution_id != retry_of
                or not pending.can_retry(thread.last_execution, context_id)
            ):
                raise StoreConflictError("This prompt is no longer eligible for Retry.", code="pending_prompt_stale")
            if source_id == pending.payload.source_id:
                raise ValueError("A retry requires a new source ID.")
            return await self._submit_thread(
                thread_id=thread_id,
                prompt=pending.payload.input(source_id=source_id or f"input_{uuid4().hex}"),
                mode=pending.payload.mode,
                skill_references=pending.payload.skill_references,
                input_surface="webui",
                ingress="owner_browser",
                retry_of=retry_of,
            )

    async def _submit_thread(
        self,
        *,
        thread_id: str,
        prompt: RunInputValue | ComposerInput,
        attachment_ids: tuple[str, ...] = (),
        mutation: ThreadConfigurationMutation | None = None,
        model_overrides: RunModelOverrides | None = None,
        skill_references: tuple[SkillReference, ...] = (),
        input_surface: Literal["tui", "webui"] | None = None,
        ingress: AppIngress | None = None,
        environment: EnvironmentSelectionPatch | None = None,
        mode: GoalMode | Literal["worktree"] = "normal",
        app_context: tuple[AppContextReference, ...] = (),
        mcp_app_view: AppView | None = None,
        draft: DraftCapture | None = None,
        strict_inputs: StrictRootInputs | None = None,
        run_capabilities: tuple[AbstractCapability[AgentContext], ...] = (),
        inbound_acp: InboundAcpScope | None = None,
        on_admitted: Callable[[RootRunReceipt], None] | None = None,
        before_admit: Callable[[], None] | None = None,
        retry_of: str | None = None,
    ) -> RootRunReceipt:
        """Share user-turn admission with ACP, which supplies its per-turn controls here."""
        prompt = deepcopy(prompt)
        attachment_ids = tuple(attachment_ids)
        if mode not in {"normal", "goal", "worktree"}:
            raise ValueError("Unknown submission mode")
        if thread_id == BOT_THREAD_ID:
            raise ThreadError("Send Bot messages through Bot chat.", code="bot_chat_required")
        submitted = None
        if (
            input_surface == "webui"
            and ingress in {"owner_browser", "guest_prompt"}
            and isinstance(prompt, ComposerInput)
            and mcp_app_view is None
            and before_admit is None
        ):
            submitted = SubmittedPrompt.capture(
                prompt,
                mode=mode,
                skill_references=skill_references,
                author_scope="guest" if ingress == "guest_prompt" else "owner",
                had_app_context=bool(app_context),
            )
            prompt = submitted.input()
        async with self._operation():
            await self._threads.require_interactive(thread_id)

            async def require_worktree_mode() -> None:
                if input_surface != "webui":
                    raise ValueError("Worktree mode is a WebUI submission mode.")
                thread = await self._threads.require_interactive(thread_id)
                configuration = await self._threads.effective_configuration(thread)
                selection = environment or EnvironmentSelectionPatch()
                default_environment = (
                    selection.default_environment
                    if "default_environment" in selection.model_fields_set
                    else configuration.default_environment
                )
                await self._thread_links.require_worktree_mode(
                    thread,
                    selection.environment_profile_id or configuration.environment_profile_id,
                    selection.local_roots if selection.local_roots is not None else configuration.local_roots,
                    default_environment,
                    selection.environment_bindings
                    if selection.environment_bindings is not None
                    else configuration.environment_bindings,
                )

            draft_clear = None
            goal = None
            if mode == "goal":
                objective = (
                    prompt.text
                    if isinstance(prompt, ComposerInput)
                    else prompt
                    if isinstance(prompt, str)
                    else "".join(
                        part
                        if isinstance(part, str)
                        else part.content
                        if isinstance(part, TextContent) and (part.metadata or {}).get("display") is not False
                        else ""
                        for part in prompt
                    )
                ).strip()
                if not objective:
                    raise ValueError("A Goal requires a task description.")
                configuration = await self._configurations.current()
                if configuration is None:
                    raise AppStateError("No accepted configuration is selected.", code="configuration_not_accepted")
                goal = GoalView(
                    objective=objective,
                    goal_id=f"goal_{uuid4().hex}",
                    max_iterations=configuration.document.max_goal_iterations,
                )

            async def prepare_prompt() -> RunInputValue:
                nonlocal draft_clear
                if mode == "worktree":
                    await require_worktree_mode()
                if draft is not None:
                    draft_clear = await self._prepare_draft_clear(thread_id, draft, reset_mode=True)
                selected_context = await self._apps().capture_context(thread_id, app_context) if app_context else ()
                prepared = await self._prepare_user_input(
                    thread_id,
                    prompt,
                    attachment_ids=attachment_ids,
                    skill_references=skill_references,
                    environment=environment,
                    mutation=mutation,
                )
                if mode == "worktree":
                    preset = TextContent(
                        WORKTREE_PRESET,
                        metadata={"display": False, "source_id": "a13n-harness-ui.worktree-mode"},
                    )
                    prepared = (preset, *((prepared,) if isinstance(prepared, str) else prepared))
                if selected_context:
                    prepared = tuple([prepared] if isinstance(prepared, str) else prepared) + tuple(
                        TextContent(
                            text,
                            metadata={
                                "source_id": "a13n-harness-ui.mcp-app-context",
                                "harness_ui": {"mcp_app_context": True},
                            },
                        )
                        for text in selected_context
                    )
                return append_surface_provenance(prepared, input_surface)

            async def authorize_app_message() -> None:
                if mcp_app_view is not None:
                    if mcp_app_view.root_thread_id != thread_id:
                        raise HarnessUiError(
                            "The App message belongs to another root.", code="mcp_app_owner_unavailable"
                        )
                    await self._apps().authorize_message(mcp_app_view)
                if before_admit is not None:
                    before_admit()

            with submit_phase("prepare"):
                prepared_prompt = await prepare_prompt() if mode == "normal" else None
            receipt = await self._root_runs.submit_prompt(
                thread_id=thread_id,
                prompt=prepared_prompt,
                mutation=mutation,
                model_overrides=model_overrides,
                environment=environment,
                goal=goal,
                reject_waiting_goal=mode in {"goal", "worktree"},
                prepare_prompt=prepare_prompt if mode != "normal" else None,
                touch=True,
                human_input=True,
                ingress=ingress,
                authorize=authorize_app_message if mcp_app_view is not None or before_admit is not None else None,
                reject_deferred=strict_inputs is not None,
                strict_inputs=strict_inputs,
                run_capabilities=(
                    *run_capabilities,
                    *(inbound_acp.capabilities(self._mcp_inputs) if inbound_acp else ()),
                ),
                inbound_acp=inbound_acp,
                on_admitted=on_admitted,
                submitted_prompt=submitted,
                retry_of=retry_of,
            )
            self._tool_executions.retry(thread_id, refresh=True)
            if draft_clear is not None:
                with submit_phase("draft_clear"):
                    await self._clear_submitted_draft(thread_id, draft_clear)
            return receipt

    async def respond_thread(
        self,
        *,
        thread_id: str,
        response: ThreadDeferredResponse,
        mutation: ThreadConfigurationMutation | None = None,
        model_overrides: RunModelOverrides | None = None,
        run_capabilities: tuple[AbstractCapability[AgentContext], ...] = (),
        inbound_acp: InboundAcpScope | None = None,
        on_admitted: Callable[[RootRunReceipt], None] | None = None,
        authorize: Callable[[], Awaitable[None]] | None = None,
    ) -> RootRunReceipt:
        async with self._operation():
            await self._threads.require_interactive(thread_id)
            if thread_id == BOT_THREAD_ID:
                return await self.bot().respond(response, mutation=mutation, model_overrides=model_overrides)
            return await self._root_runs.submit_response(
                thread_id=thread_id,
                response=response,
                mutation=mutation,
                model_overrides=model_overrides,
                touch=True,
                run_capabilities=(
                    *run_capabilities,
                    *(inbound_acp.capabilities(self._mcp_inputs) if inbound_acp else ()),
                ),
                inbound_acp=inbound_acp,
                on_admitted=on_admitted,
                authorize=authorize,
            )

    async def respond_decisions(
        self,
        *,
        thread_id: str,
        response: DecisionResponseBatch,
        mutation: ThreadConfigurationMutation | None = None,
        model_overrides: RunModelOverrides | None = None,
    ) -> RootRunReceipt:
        projected = await self.thread_decisions(
            thread_id=thread_id,
            expected_continuation_id=response.expected_continuation_id,
        )
        if projected is None:
            raise AppStateError("The selected Thread has no pending decisions.", code="thread_deferred_not_pending")
        kinds = {item.request_id: item.kind for item in projected.requests}
        supplied = {item.request_id for item in response.responses}
        if not supplied <= set(kinds):
            raise AppStateError(
                "The decision response contains an unknown request.",
                code="thread_deferred_response_incomplete",
            )
        converted = []
        for item in response.responses:
            expected_kind = kinds[item.request_id]
            if isinstance(item, QuestionResponse):
                if expected_kind != "question":
                    raise AppStateError(
                        "A decision response kind does not match its request.",
                        code="thread_deferred_response_kind_mismatch",
                    )
                converted.append(
                    ExternalToolResult(
                        request_id=item.request_id,
                        result={
                            "answers": {
                                key: list(value) if isinstance(value, tuple) else value
                                for key, value in item.answers.items()
                            },
                            **({} if item.response is None else {"response": item.response}),
                        },
                    )
                )
            else:
                if item.kind != expected_kind:
                    raise AppStateError(
                        "A decision response kind does not match its request.",
                        code="thread_deferred_response_kind_mismatch",
                    )
                converted.append(item)
        return await self.respond_thread(
            thread_id=thread_id,
            response=ThreadDeferredResponse(
                expected_continuation_id=response.expected_continuation_id,
                responses=tuple(converted),
            ),
            mutation=mutation,
            model_overrides=model_overrides,
        )

    async def tool_executions(
        self,
        thread_id: str,
        *,
        offset: int = 0,
        limit: int = 20,
        active: bool | None = None,
        kind: Literal["external"] | None = None,
    ) -> tuple[ToolExecutionView, ...]:
        async with self._operation():
            await self._threads.get(thread_id)
            runtime = self._tool_executions.runtime
            if active is None and kind is None:
                records = await runtime.summarize(thread_id, offset=offset, limit=limit)
            else:
                records = await self._store.tool_executions.list(
                    thread_id, offset=offset, limit=limit, active=active, external=kind == "external"
                )
            views = []
            for record in records:
                if record.external_kind is not None:
                    saved = await runtime.result(thread_id, record.execution_id)
                    if saved is None or (active is not None and active == saved.record.terminal):
                        continue
                    views.append(execution_view(saved.record, saved.external))
                else:
                    views.append(execution_view(record))
            return tuple(views)

    async def respond_tool_execution(
        self, thread_id: str, execution_id: str, response: ToolExecutionResponse
    ) -> ToolExecutionView:
        async with self._operation():
            await self._threads.require_interactive(thread_id)
            settled = await self._store.tool_executions.settle_external(
                thread_id, execution_id, status=response.status, value=response.value, error=response.error
            )
            self._tool_executions.retry(thread_id, refresh=True)
            await self._tool_execution_changed(thread_id)
            return execution_view(settled.record, settled.external)

    async def tool_execution_output(self, thread_id: str, execution_id: str) -> ToolExecutionOutputView:
        """Read the original result/tail without consuming model delivery or changing execution."""
        async with self._operation():
            await self._threads.get(thread_id)
            runtime = self._tool_executions.runtime
            saved = await runtime.result(thread_id, execution_id)
            if saved is None:
                raise ThreadError(
                    "The tool execution is unavailable in this Thread.", code="tool_execution_unavailable"
                )
            record = saved.record
            input_text, input_truncated = await self._projections.tool_execution_input(thread_id, record.tool_call_id)
            value = saved.result
            live = False
            if not record.terminal and record.tool_name == "shell_exec":
                value = await runtime.call_resource(
                    thread_id, execution_id, {"operation": "wait", "timeout_seconds": 0}
                )
                live = value is not None
            if value is None and not (record.terminal and record.result_available):
                expired = await self._store.tool_executions.output_expired(thread_id, execution_id)
                return ToolExecutionOutputView(
                    execution=execution_view(record, saved.external),
                    input=input_text,
                    input_truncated=input_truncated,
                    state="expired" if expired else "unavailable" if record.terminal else "pending",
                )
            if isinstance(value, ToolReturn):
                value = value.return_value
            truncated = isinstance(value, dict) and value.get("truncated") is True
            if (
                isinstance(value, dict)
                and truncated
                and isinstance(value.get("result"), str)
                and "output_chars" in value
            ):
                value = value["result"]
            if isinstance(value, str):
                text, value_truncated = value[:65536], len(value) > 65536
            else:
                text, value_truncated = _bounded_json_preview(value, 65536)
            return ToolExecutionOutputView(
                execution=execution_view(record, saved.external),
                input=input_text,
                input_truncated=input_truncated,
                text=text,
                truncated=truncated or value_truncated,
                state="available",
                live=live,
            )

    async def cancel_tool_execution(self, thread_id: str, execution_id: str) -> ToolExecutionView:
        async with self._operation():
            await self._threads.require_interactive(thread_id)
            runtime = self._tool_executions.runtime
            existing = await runtime.info(thread_id, execution_id)
            if existing is not None and existing.external_kind is not None:
                settled = await self._store.tool_executions.settle_external(thread_id, execution_id, status="cancelled")
                await self._tool_execution_changed(thread_id)
                return execution_view(settled.record, settled.external)
            record = await runtime.cancel(thread_id, execution_id)
            if record is None:
                raise RunCoordinationError(
                    "The tool execution is unavailable in this Thread.", code="tool_execution_unavailable"
                )
            await self._tool_execution_changed(thread_id)
            return execution_view(record)

    async def _tool_execution_changed(self, thread_id: str) -> None:
        await self._summary_hub.publish(kind="tool_execution", thread_id=thread_id)

    async def _completion_waits_for_acp_prompt(self, thread_id: str) -> bool:
        thread = await self._store.threads.get(thread_id)
        return thread is None or thread.parent_thread_id is None

    def _publish_acp_background_ready(self, thread_id: str, execution_id: str) -> None:
        self._summary_hub.publish_nowait(kind="acp_background_ready", thread_id=thread_id, execution_id=execution_id)

    async def _deliver_tool_completion(
        self, thread_id: str, prompt: str, execution_ids: tuple[str, ...]
    ) -> bool | Literal["unknown"]:
        return await self._deliver_background_input(thread_id, prompt, execution_ids, source="tool_execution")

    async def _deliver_subagent_input(self, thread_id: str, prompt: str, execution_ids: tuple[str, ...]) -> bool:
        return (
            await self._deliver_background_input(thread_id, prompt, execution_ids, source="async_subagent")
        ) is not False

    async def _deliver_background_input(
        self,
        thread_id: str,
        prompt: str,
        execution_ids: tuple[str, ...],
        *,
        source: Literal["async_subagent", "tool_execution"],
    ) -> bool | Literal["unknown"]:
        if self._state is not AppState.ready:
            return False
        operation = await self._root_runs.active(thread_id)
        if thread_id == BOT_THREAD_ID and operation is None:
            # An idle Bot lists retained work on its next permitted Run; completion never starts one.
            return True
        detail = await self._projections.detail(thread_id)
        if detail.thread.archived or detail.thread.memory_scope is not None or detail.deferred_requests:
            return False

        external_completions: list[datetime] = []
        question_executions = []
        if source == "tool_execution":
            for execution_id in execution_ids:
                record = await self._tool_executions.runtime.info(thread_id, execution_id)
                if record is not None and record.external_kind is not None and record.completed_at is not None:
                    external_completions.append(record.completed_at)
                    if record.external_kind == "ask_user_question" and record.status == "succeeded":
                        execution = await self._tool_executions.runtime.result(thread_id, execution_id)
                        if execution is not None:
                            question_executions.append(execution)

        async def require_pending_completions() -> None:
            pending = await self._store.tool_executions.pending(thread_id, include=execution_ids)
            if not execution_ids or not set(execution_ids).issubset(record.execution_id for record in pending):
                raise RunCoordinationError("A tool result is no longer pending.", code="tool_completion_not_eligible")

        def can_wake(last: ThreadExecution | None) -> bool:
            if last is None:
                return False
            if last.status == "completed":
                return True
            if not external_completions:
                return False
            latest_answer = max(external_completions)
            if last.status == "failed":
                # A failed successor may not reuse the answer that started it.
                return latest_answer > last.submitted_at
            # Stop pauses completion wake. A new explicit response can wake a
            # cancelled Thread; an answer that was queued before Stop cannot.
            return last.status == "cancelled" and last.completed_at is not None and latest_answer > last.completed_at

        def before_accept() -> None:
            if self._state is not AppState.ready:
                raise RunCoordinationError("The App is stopping.", code="app_stopping")

        async def authorize() -> None:
            # Called under root admission fencing after capture. A retained result
            # cannot authorize a new attempt after cancellation or process loss.
            thread = await self._store.threads.get(thread_id)
            if thread is None or thread.archived or not can_wake(thread.last_execution):
                raise RunCoordinationError(
                    "The last root execution cannot continue automatically.", code="tool_completion_not_eligible"
                )
            if source == "tool_execution":
                await require_pending_completions()
            before_accept()

        # Lifecycle hints are model context, not human-authored messages. Keep
        # the annotation through active steering and idle continuation alike.
        question_receipts = bound_question_receipts(question_executions) if question_executions else ()
        content = background_input(
            prompt,
            execution_ids,
            source=source,
            private=bool(external_completions),
            question_receipts=question_receipts,
        )
        if detail.thread.parent_thread_id is not None:
            return await self._subagent_operator.deliver_tool_completion(
                thread_id, content, before_accept=before_accept
            )
        if operation is not None:

            async def before_remote_offer() -> None:
                # Persist before crossing the ACP wire, including when shutdown
                # interrupts the request before the peer answers.
                await self._store.tool_executions.mark_uncertain(thread_id, execution_ids)

            async def restore_unoffered() -> None:
                await self._store.tool_executions.restore_unoffered(thread_id, execution_ids)

            result = await self._root_runs.steer(
                receipt_id=operation.receipt.receipt_id,
                message=content,
                immediate=False,
                before_accept=before_accept,
                authorize=require_pending_completions if external_completions else None,
                before_remote_offer=before_remote_offer if source == "tool_execution" else None,
                restore_unoffered=restore_unoffered if source == "tool_execution" else None,
            )
            if isinstance(result, RootControlResult) and result.delivery == "unknown":
                return "unknown"
            return result.accepted
        # Repeated completion offers must not prepare a Run that is already
        # ineligible. The fenced authorize callback rechecks after capture waits.
        if not can_wake(detail.thread.last_execution):
            return False
        try:
            await self._root_runs.submit_prompt(
                thread_id=thread_id,
                prompt=content,
                reject_deferred=True,
                authorize=authorize,
                inherit_interactive_schedules=source == "tool_execution",
            )
        except RunCoordinationError:
            return False
        return True

    async def _deliver_browser_handback(self, thread_id: str, prompt: str, current: Callable[[], bool]) -> bool:
        if thread_id == BOT_THREAD_ID:
            return True
        if self._state is not AppState.ready or not current():
            return False
        detail = await self._projections.detail(thread_id)
        if (
            detail.thread.archived
            or detail.thread.memory_scope is not None
            or detail.thread.parent_thread_id is not None
            or detail.deferred_requests
        ):
            return False

        def before_accept() -> None:
            # Check at native enqueue or idle admission, after all preparation waits.
            if self._state is not AppState.ready or not current():
                raise RunCoordinationError("Browser handback notice is no longer current.", code="browser_notice_stale")

        async def authorize() -> None:
            before_accept()

        content = (ContentItem(prompt, ContentMetadata(display=False, source_id="browser.handback")),)
        operation = await self._root_runs.active(thread_id)
        if operation is not None:
            result = await self._root_runs.steer(
                receipt_id=operation.receipt.receipt_id, message=content, immediate=False, before_accept=before_accept
            )
            return result.accepted
        try:
            await self._root_runs.submit_prompt(
                thread_id=thread_id,
                prompt=content,
                authorize=authorize,
                reject_deferred=True,
                inherit_interactive_schedules=True,
            )
        except RunCoordinationError:
            return False
        return True

    async def emit_app_card(self, card: AppCard) -> None:
        async with self._operation():
            await self._root_runs.emit_app_card(card)

    async def get_root_operation(self, receipt_id: str, *, guest: bool = False) -> RootOperationView:
        async with self._operation():
            return await self._root_runs.get(receipt_id, guest=guest)

    async def host_activity(self) -> HostActivitySnapshot:
        async with self._operation():
            deferred = set(await self._store.threads.waiting_root_ids())
            blocked: set[str] = set()
            if self._mcp_inputs is not None:
                for candidate in self._mcp_inputs.pending_thread_ids():
                    thread = await self._store.threads.get(candidate)
                    while thread is not None and thread.parent_thread_id is not None:
                        thread = await self._store.threads.get(thread.parent_thread_id)
                    if thread is not None:
                        blocked.add(thread.thread_id)
            active = set(await self._root_runs.active_thread_ids())
            running = tuple(sorted(active - blocked))
            waiting = tuple(sorted((deferred - active) | blocked))
            return HostActivitySnapshot(
                state="busy" if running else "waiting" if waiting else "idle",
                running_count=len(running),
                waiting_count=len(waiting),
                running_threads=running,
                waiting_threads=waiting,
            )

    async def active_root_thread_ids(self) -> tuple[str, ...]:
        """Lightweight process-local observation capacity, without Thread projections."""
        async with self._operation():
            return await self._root_runs.active_thread_ids()

    async def active_root_operation(self, thread_id: str, *, guest: bool = False) -> RootOperationView | None:
        async with self._operation():
            return await self._root_runs.active(thread_id, guest=guest)

    async def wait_root_operation(
        self,
        receipt_id: str,
        *,
        timeout_seconds: float | None = None,
    ) -> RootOperationView:
        async with self._operation():
            return await self._root_runs.wait(receipt_id, timeout_seconds=timeout_seconds)

    async def steer_root_operation(
        self,
        *,
        receipt_id: str,
        message: str | ComposerInput,
        skill_references: tuple[SkillReference, ...] = (),
        attachment_ids: tuple[str, ...] = (),
        draft: DraftCapture | None = None,
        allow_acp_interrupt: bool = True,
        acknowledge_inbox: bool = False,
        guest: bool = False,
    ) -> RootControlResult:
        through = datetime.now(UTC) if acknowledge_inbox else None
        async with self._operation():
            operation = await self._root_runs.get(receipt_id)
            if operation.receipt.thread_id == BOT_THREAD_ID:
                raise ThreadError("Use Bot chat to send Bot input.", code="bot_chat_required")
            await self._threads.require_interactive(operation.receipt.thread_id)
            draft_clear = await self._prepare_draft_clear(operation.receipt.thread_id, draft)
            catalog = (
                await self._terminal_projections.skill_catalog(thread_id=operation.receipt.thread_id)
                if skill_references
                else None
            )
            selected_skills = (
                self._terminal_projections.validate_references_against(catalog, skill_references)
                if catalog is not None
                else ()
            )
            prepared = (
                await self._prepare_input(operation.receipt.thread_id, message, attachment_ids)
                if attachment_ids or isinstance(message, ComposerInput)
                else message
            )
            if catalog is not None:
                prepared = prepare_skill_input(prepared, catalog, selected_skills)
            source = await self._configurations.current()
            result = await self._root_runs.steer(
                receipt_id=receipt_id,
                message=prepared,
                immediate=source is None or source.document.input.steering_mode == "immediate",
                allow_acp_interrupt=allow_acp_interrupt,
                guest=guest,
                touch=True,
            )
            if result.accepted:
                self._tool_executions.retry(operation.receipt.thread_id, refresh=True)
                if self._browsers is not None:
                    self._browsers.handback.user_input(operation.receipt.thread_id)
                await self._clear_submitted_draft(operation.receipt.thread_id, draft_clear)
                if through is not None:
                    await self.inbox().acknowledge_owner_input(operation.receipt.thread_id, through=through)
            return result

    async def steer_root_operation_strict(
        self,
        receipt_id: str,
        *,
        input_id: str,
        message: ComposerInput,
        skill_references: tuple[SkillReference, ...] = (),
        notify: bool = True,
    ) -> InputDelivery:
        async with self._operation():
            operation = await self._root_runs.get(receipt_id)

            async def prepare(source_id: str) -> RunInputValue:
                return await self._prepare_user_input(
                    operation.receipt.thread_id,
                    replace(message, source_id=source_id),
                    skill_references=skill_references,
                )

            return await self._root_runs.steer_strict(receipt_id, input_id=input_id, prepare=prepare, notify=notify)

    async def cancel_root_operation(self, receipt_id: str) -> RootControlResult:
        async with self._operation():
            operation = await self._root_runs.get(receipt_id)
            await self._threads.require_interactive(operation.receipt.thread_id)
            return await self._root_runs.cancel(receipt_id)

    async def query_child_executions(
        self,
        *,
        parent_thread_id: str,
        execution_id: str | None = None,
        cursor: str | None = None,
        limit: int = 20,
        latest: bool = False,
    ) -> ChildExecutionPage:
        async with self._operation():
            return await self._subagent_operator.query_child_executions(
                parent_thread_id=parent_thread_id,
                execution_id=execution_id,
                cursor=cursor,
                limit=limit,
                latest=latest,
            )

    async def wait_child_executions(
        self,
        *,
        parent_thread_id: str,
        execution_id: str | None = None,
        cursor: str | None = None,
        limit: int = 20,
        timeout_seconds: float | None = None,
    ) -> ChildExecutionPage:
        async with self._operation():
            return await self._subagent_operator.wait_child_executions(
                parent_thread_id=parent_thread_id,
                execution_id=execution_id,
                cursor=cursor,
                limit=limit,
                timeout_seconds=timeout_seconds,
            )

    async def steer_child_execution(
        self,
        *,
        parent_thread_id: str,
        execution_id: str,
        message: str,
    ) -> ChildControlResult:
        async with self._operation():
            await self._threads.require_interactive(parent_thread_id)
            source = await self._configurations.current()
            result = await self._subagent_operator.steer_execution(
                parent_thread_id=parent_thread_id,
                execution_id=execution_id,
                message=message,
                immediate=source is None or source.document.input.steering_mode == "immediate",
            )
            if result.accepted:
                head = await self._store.child_executions.get(execution_id)
                if head is not None:
                    self._tool_executions.retry(head.child_thread_id, refresh=True)
            return ChildControlResult(
                execution_id=result.execution_id,
                accepted=result.accepted,
                enqueue_id=result.enqueue_id,
            )

    async def cancel_child_execution(
        self,
        *,
        parent_thread_id: str,
        execution_id: str,
    ) -> ChildControlResult:
        async with self._operation():
            await self._threads.require_interactive(parent_thread_id)
            result = await self._subagent_operator.cancel_execution(
                parent_thread_id=parent_thread_id,
                execution_id=execution_id,
            )
            return ChildControlResult(
                execution_id=result.execution_id,
                accepted=result.accepted,
                persisted_status=result.status,
            )

    async def setup_status(self, *, rediscover: bool = False) -> SetupStatus:
        """Discover compatible accounts without login, token refresh, or model calls."""
        async with self._operation(), self._configuration_lock:
            if rediscover:
                self._codex_account, self._grok_account, errors = await self._rediscover_accounts()
                self._codex_account_error = errors.get(Provider.CODEX)
                self._grok_account_error = errors.get(Provider.GROK)
            providers: list[SetupProvider] = []
            for provider in Provider:
                try:
                    account = await self._inspect_builtin_model_account(provider)
                    selected = account.usable or (
                        account.availability is Availability.AVAILABLE
                        and account.required_action is RequiredAction.REFRESH
                    )
                    providers.append(
                        SetupProvider(
                            provider=provider.value,
                            available=selected,
                            selected=selected,
                            action=account.required_action.value,
                            diagnostic=account.message
                            if account.required_action is RequiredAction.REAUTHENTICATE
                            else None,
                        )
                    )
                except (AccountStoreError, AppStateError) as exc:
                    providers.append(
                        SetupProvider(
                            provider=provider.value,
                            available=False,
                            selected=False,
                            action="retry",
                            diagnostic=str(exc),
                        )
                    )
            for key in self._catalog.model_providers.registrations:
                try:
                    account = await self._inspect_plugin_account(key)
                    providers.append(
                        SetupProvider(
                            provider=key,
                            available=account.usable,
                            selected=account.usable,
                            action=account.required_action.value,
                        )
                    )
                except AccountStoreError as exc:
                    providers.append(
                        SetupProvider(
                            provider=key, available=False, selected=False, action="retry", diagnostic=str(exc)
                        )
                    )
            current = await self._configurations.current()
            defaults = None if current is None else current.document.defaults
            path = self._require_configuration_path()

            def untouched() -> bool:
                return not path.exists() and not any(
                    any((path.parent / directory).glob("**/*.*")) for directory in SETUP_DIRECTORIES
                )

            return SetupStatus(
                needed=(
                    current is None or defaults is None or defaults.agent not in (current.agents | current.acp_agents)
                ),
                fresh=(
                    current is None or not (current.agents or current.acp_agents or current.models or current.projects)
                )
                and self._candidate_error is None
                and await to_thread.run_sync(untouched),
                draft_scope=hashlib.sha256(f"{path.resolve()}\0{self._store.layout.root}".encode()).hexdigest()[:24],
                configuration_path=str(path),
                suggested_project_path=str(Path.cwd()),
                providers=tuple(providers),
                detected_env_keys=tuple(
                    sorted(
                        {
                            provider.credential_env
                            for provider in API_PROVIDERS
                            if (os.environ.get(provider.credential_env) or "").strip()
                        }
                    )
                ),
                agents={}
                if current is None
                else {key: value.name for key, value in (current.agents | current.acp_agents).items()},
                acp_presets={} if current is None else {key: value.preset for key, value in current.acp_agents.items()},
                projects={} if current is None else {key: value.name for key, value in current.projects.items()},
                project_paths={}
                if current is None
                else {key: tuple(root.path for root in value.roots) for key, value in current.projects.items()},
                default_agent=None if defaults is None else defaults.agent,
                default_project=None if defaults is None else defaults.project,
                environment_profile="environment-native"
                if defaults is None or defaults.environment_profile is None
                else defaults.environment_profile,
                diagnostic=None if self._candidate_error is None else str(self._candidate_error),
            )

    async def model_logo_urls(self) -> tuple[str, ...]:
        """Read logo metadata from built-in and admitted provider connections."""
        async with self._operation():
            return (
                *(
                    item.account.logo_url
                    for item in SUBSCRIPTION_CONNECTIONS
                    if item.account is not None and item.account.logo_url is not None
                ),
                *(
                    item.declaration.logo_url
                    for item in self._catalog.model_providers.registrations.values()
                    if item.declaration.logo_url is not None
                ),
            )

    async def model_choices(self) -> ModelChoices:
        async with self._operation():
            catalog = self._catalog.model_providers
            return ModelChoices(
                connections=(
                    *model_connections(),
                    *(plugin_connection(item) for item in catalog.registrations.values()),
                ),
                diagnostics=tuple(catalog.diagnostics),
            )

    async def model_account_candidates(self, provider: Provider | str) -> tuple[AccountCandidate, ...]:
        async with self._operation():
            account = self._account(self._builtin_account_provider(provider))
            return await account.candidates() if isinstance(account, CopilotAccountStore | ChatGPTAccountStore) else ()

    async def select_model_account(self, provider: Provider | str, selection: AccountSelection) -> AccountProjection:
        async with self._operation():
            account = self._account(self._builtin_account_provider(provider))
            if not isinstance(account, CopilotAccountStore | ChatGPTAccountStore):
                raise AppStateError(
                    "This account has no source-selection action.", code="account_selection_unsupported"
                )
            return await account.select(selection)

    async def discover_account_models(
        self, provider: Provider | str, account_id: str | None = None
    ) -> tuple[ModelChoice, ...]:
        """Explicit account-scoped discovery, separate from the public model directory."""
        from a13n_harness.providers.model.oauth import discover_copilot_models

        async with self._operation():
            registration = self._catalog.model_providers.get(provider)
            if registration is not None:
                if not registration.declaration.supports_model_discovery:
                    raise AppStateError(
                        "This provider does not offer model discovery.", code="model_discovery_unsupported"
                    )
                accounts = (
                    (await self.subscription_accounts.get(account_id, available=True),)
                    if account_id
                    else tuple(
                        sorted(
                            await self.subscription_accounts.list(), key=lambda a: a.id != f"acct-{provider}-default"
                        )
                    )
                )
                for account in accounts:
                    if account.provider != provider or not account.enabled:
                        continue
                    store = self.subscription_accounts.store(account)
                    assert isinstance(store, PluginAccountStore)
                    if (await store.read()).account is None:
                        continue
                    source = PluginCredentialSource(store, registration)
                    try:
                        with fail_after(10):
                            async with provider_http_client(registration.declaration, discovery=True) as client:
                                models = await registration.plugin.discover_models(
                                    AccountContext(client, source.bearer_auth)
                                )
                                choices = tuple(plugin_model_choice(item) for item in models)
                        self._discovered_models[provider] = choices
                        return choices
                    except Exception:
                        raise AppStateError(
                            "Model discovery failed for the selected account.", code="model_discovery_failed"
                        ) from None
                raise AppStateError(
                    "Connect an available account to discover models.", code="subscription_account_unavailable"
                )
            if account_id is not None:
                raise AppStateError(
                    "This provider does not accept a managed account.", code="account_provider_mismatch"
                )
            if self._builtin_account_provider(provider) is Provider.CHATGPT:
                from a13n_harness.providers.model.chatgpt import discover_chatgpt_models

                try:
                    models = await discover_chatgpt_models(credential_source=self._chatgpt_account.source())
                    return tuple(ModelChoice(value=item.slug, label=item.display_name) for item in models)
                except Exception:
                    raise AppStateError(
                        "ChatGPT model discovery failed. Check the selected registration and account access.",
                        code="model_discovery_failed",
                    ) from None
            if self._builtin_account_provider(provider) is not Provider.COPILOT:
                raise AppStateError("This account has no model-discovery action.", code="model_discovery_unsupported")
            try:
                before = await self._copilot_account.load()
                ids = await discover_copilot_models(credential_source=self._copilot_account)
                after = await self._copilot_account.load()
                if (before.source_id, before.account_id) != (after.source_id, after.account_id):
                    raise ValueError("The selected account changed during discovery")
            except Exception:
                raise AppStateError(
                    "Copilot model discovery failed. Check the selected account, subscription and organization policy.",
                    code="model_discovery_failed",
                ) from None
            return tuple(ModelChoice(value=model_id, label=model_id) for model_id in ids)

    async def model_catalog(self) -> ModelCatalogSnapshot:
        async with self._operation():
            return await self._model_catalog.read()

    async def model_options(self, request: ModelOptionsRequest) -> ModelOptions:
        async with self._operation():
            return model_options(
                request,
                self._catalog.model_providers.get(request.connection),
                self._discovered_models.get(request.connection, ()),
            )

    async def prepare_model(self, request: ModelRecipeRequest) -> ModelRecipe:
        async with self._operation():
            return prepare_model(
                request,
                self._catalog.model_providers.get(request.connection),
                self._discovered_models.get(request.connection, ()),
            )

    def _validate_setup_configuration(self, candidate: LoadedHarnessUiConfiguration, selection: SetupSelection) -> None:
        self._configurations.validate(candidate)
        if selection.primary_acp_agent is not None and selection.set_as_default and not selection.is_addition:
            configuration = resolve_thread_configuration(
                candidate, RootThreadDefaults(agent_id=candidate.document.defaults.agent)
            )
            self._threads.acp_workspace(configuration)

    async def preview_setup(self, selection: SetupSelection) -> SetupPreview:
        async with self._operation(), self._configuration_lock:
            preview = await preview_setup(
                self._require_configuration_path(),
                selection,
                validate_candidate=lambda candidate: self._validate_setup_configuration(candidate, selection),
                content_plugin_root=self._content_plugin_root,
            )
            if selection.updates_workspace and selection.project is None:
                preview = preview.model_copy(update={"project_paths": (str(self._store.layout.staging),)})
            return preview

    async def apply_setup(self, selection: SetupSelection) -> SetupPublication:
        async with self._operation(), self._configuration_lock:

            def validate_candidate(candidate: LoadedHarnessUiConfiguration) -> None:
                self._validate_setup_configuration(candidate, selection)
                if selection.updates_workspace and selection.environment_profile == "environment-sandbox":
                    roots = (
                        tuple(Path(root.path).resolve() for root in candidate.projects[selection.project].roots)
                        if selection.project is not None
                        else (self._store.layout.staging,)
                    )
                    if any(root not in self._sandbox_ready_paths for root in roots):
                        raise AppStateError(
                            "Run Sandbox preflight for the selected execution directory before applying setup, or explicitly choose Full Control.",
                            code="sandbox_preflight_required",
                        )

            result = await publish_setup(
                self._require_configuration_path(),
                selection,
                validate_candidate=validate_candidate,
                content_plugin_root=self._content_plugin_root,
            )
            await self._reload_configuration_from_path()
            return result

    async def pair_device(self, request: PairingRequest, credential: str) -> PairingResponse:
        async with self._operation(), self._configuration_lock:
            source = await self._configurations.current()
            return self._device_pairings.poll(request, credential, {} if source is None else source.devices)

    async def pending_device_pairings(self) -> tuple[PairingChallenge, ...]:
        async with self._operation(), self._configuration_lock:
            return self._device_pairings.list_pending()

    async def approve_device_pairing(self, pairing_id: str) -> DeviceSummary:
        async with self._operation(), self._configuration_lock:
            source = await self._configurations.current()
            resource = self._device_pairings.approve(pairing_id, {} if source is None else source.devices)
            if source is None or resource.id not in source.devices:
                result = await mutate_configuration_source(
                    self._require_configuration_path(),
                    f"devices/{resource.id}.yaml",
                    ResourceMutationRequest(content=resource.model_dump_json(indent=2)),
                    validate_candidate=self._configurations.validate,
                    content_plugin_root=self._content_plugin_root,
                )
                await self._accept_mutation(result)
            self._device_pairings.approved(pairing_id)
            return DeviceSummary.from_resource(resource)

    async def reject_device_pairing(self, pairing_id: str) -> None:
        async with self._operation(), self._configuration_lock:
            self._device_pairings.reject(pairing_id)

    async def revoke_device(self, device_id: str) -> DeviceSummary:
        async with self._operation(), self._configuration_lock:
            source = await self._configurations.current()
            resource = await self._device_resource(device_id)
            authentication = resource.authentication
            if not isinstance(authentication, PairedDeviceAuthentication):
                raise HarnessUiError("Only paired Device registrations can be revoked.", code="device_not_paired")
            assert source is not None
            relative_path = next(item.relative_path for item in source.sources if item.resource_id == device_id)
            revoked = resource.model_copy(
                update={"authentication": authentication.model_copy(update={"revoked": True})}
            )
            result = await mutate_configuration_source(
                self._require_configuration_path(),
                relative_path,
                ResourceMutationRequest(content=revoked.model_dump_json(indent=2)),
                validate_candidate=self._configurations.validate,
                content_plugin_root=self._content_plugin_root,
            )
            # Persist first. Even if acceptance fails, close captured runtime scopes;
            # future process startup reads the revoked source rather than restoring trust.
            with CancelScope(shield=True):
                try:
                    await self._devices.revoke(resource)
                finally:
                    await self._accept_mutation(result)
            return DeviceSummary.from_resource(revoked)

    async def list_devices(self) -> tuple[DeviceSummary, ...]:
        async with self._operation():
            source = await self._configurations.current()
            if source is None:
                return ()
            return tuple(DeviceSummary.from_resource(item) for item in source.devices.values())

    async def _device_resource(self, device_id: str) -> DeviceResource:
        source = await self._configurations.current()
        resource = None if source is None else source.devices.get(device_id)
        if resource is None:
            raise HarnessUiError("The selected Device is not configured.", code="device_missing")
        return resource

    async def environment_monitoring(self) -> MonitoringCatalog:
        async with self._operation():
            return await self._environment_monitoring.catalog()

    async def environment_metrics(self, target_id: str) -> MonitoringDetail:
        async with self._operation():
            return await self._environment_monitoring.detail(target_id)

    async def device_info(self, device_id: str) -> DeviceInfo:
        async with self._operation():
            return await self._devices.info(await self._device_resource(device_id))

    async def device_directories(
        self, device_id: str, *, path: str | None = None, offset: int = 0, limit: int = 100
    ) -> DirectoryListResult:
        async with self._operation():
            return await self._devices.list_directories(
                await self._device_resource(device_id), path=path, offset=offset, limit=limit
            )

    async def authenticate_device_attachment(self, device_id: str, token: str) -> DeviceAttachment:
        async with self._operation():
            return await self._devices.authenticate_attachment(await self._device_resource(device_id), token)

    async def attach_device(self, attachment: DeviceAttachment, connection: WebSocketConnection) -> None:
        async with self._operation():
            await self._devices.attach(attachment, connection)

    async def claim_device_browser_tunnel(self, device_id: str, token: str, tunnel_token: str) -> PendingTunnel | None:
        async with self._operation():
            resource = await self._device_resource(device_id)
            digest = await self._devices.authenticate_browser_credential(resource, token)
            return await self._devices.browsers.claim(device_id, digest, tunnel_token)

    async def serve_device_browser_tunnel(self, pending: PendingTunnel, socket: DeviceWebSocket) -> None:
        async with self._operation():
            socket.identify(
                device_id=pending.carrier.device_id, session_id=pending.session_id, generation=pending.generation
            )
            transport = socket.cdp_transport()
            browsers = self._devices.browsers
            if not browsers.activate(pending, transport):
                await transport.close()
                return
            try:
                await socket.wait_closed()
            finally:
                with CancelScope(shield=True):
                    await browsers.tunnel_closed(
                        pending,
                        transport,
                        socket.close_code,
                        initiator=socket.close_initiator or "transport",
                        exception_type=socket.exception_type,
                    )
                    await transport.close()

    async def device_browser_status(self, device_id: str) -> DeviceBrowserStatus:
        async with self._operation():
            await self._device_resource(device_id)
            return await self._devices.browser_status(device_id)

    async def thread_device_browser_status(self, thread_id: str) -> tuple[DeviceBrowserStatus, ...]:
        async with self._operation():
            inspection = await self.inspect_thread_configuration(thread_id)
            keys = inspection.next_run.configuration.browser_bindings
            return tuple(await asyncio.gather(*(self._devices.browser_status(key) for key in keys if key != "host")))

    async def prepare_device_browser(self, device_id: str, command: DeviceBrowserPrepare) -> DeviceBrowserStatus:
        async with self._operation():
            await self._device_resource(device_id)
            return await self._devices.browsers.prepare(device_id, command)

    async def stop_device_browser(self, device_id: str, action: BrowserStopAction) -> DeviceBrowserStatus:
        async with self._operation():
            await self._device_resource(device_id)
            return await self._devices.browsers.stop(device_id, action)

    async def configure_local_environment(self, profile_id: LocalProfileId) -> EnvironmentReadiness:
        """Explicitly prepare and publish the default for new Threads only."""
        import yaml

        readiness = await self.preflight_environment(profile_id)
        if not readiness.ready:
            return readiness
        async with self._operation(), self._configuration_lock:
            path = self._require_configuration_path()
            view = source_view(await self._configurations.current(), path, path.name)
            if not view.writable or not view.content_available:
                raise ConfigurationError("Root configuration is not editable.", code="configuration_unavailable")
            document = yaml.safe_load(view.content or "") or {}
            document.setdefault("defaults", {})["environment_profile"] = profile_id
            result = await mutate_configuration_source(
                path,
                path.name,
                ResourceMutationRequest(content=yaml.safe_dump(document, sort_keys=False, allow_unicode=True)),
                validate_candidate=self._configurations.validate,
                content_plugin_root=self._content_plugin_root,
            )
            await self._accept_mutation(result)
        return readiness

    async def add_computer_model(self, request: ComputerQuickModelRequest) -> ComputerModelChoice:
        import yaml

        async with self._operation(), self._configuration_lock:
            path = self._require_configuration_path()
            await self._reload_configuration_from_path()
            source = await self._configurations.current()
            if source is None:
                raise ConfigurationError("Initialize the configuration first.", code="configuration_missing")
            if request.api_key is not None and request.credential_ref is not None:
                raise ConfigurationError("Choose one credential source.", code="computer_credential_conflict")
            spec = QUICK_MODEL_SPECS_BY_ID[request.preset]
            explicit_base_url = "base_url" in request.model_fields_set
            requested_base_url: str | None = None
            if request.base_url is not None and request.base_url.strip():
                from a13n_harness_ui.model_presets import validate_base_url

                try:
                    requested_base_url = validate_base_url(request.base_url.strip())
                except ValueError as error:
                    raise ConfigurationError(str(error), code="invalid_base_url") from error
            if request.api_key is None:
                for model in source.models.values():
                    existing_url = model.model_configuration.get("base_url")
                    normalized_existing_url = (
                        existing_url.strip() if isinstance(existing_url, str) and existing_url.strip() else None
                    )
                    if (
                        route_matches_preset(model.route, spec)
                        and isinstance(model.authentication, ApiKeyAuthentication)
                        and (
                            request.credential_ref is None
                            or model.authentication.credential_ref == request.credential_ref
                        )
                        and (not explicit_base_url or normalized_existing_url == requested_base_url)
                        and await computer_api_key(model.authentication, self._api_keys)
                    ):
                        choice = computer_model_choice(model)
                        assert choice is not None
                        return choice
            model_id = spec.model_id_prefix
            suffix = 1
            while model_id in source.models or (path.parent / "models" / f"{model_id}.yaml").exists():
                suffix += 1
                model_id = f"{spec.model_id_prefix}-{suffix}"
            relative_path = f"models/{model_id}.yaml"
            resolved_base_url = requested_base_url
            if request.api_key is not None:
                credential = f"credential-{spec.provider}-live-{uuid4().hex[:16]}"
                await self._api_keys.put(ApiKeyInput(credential_ref=credential, key=request.api_key))
                authentication = ApiKeyAuthentication(kind="api_key", credential_ref=credential)
            elif request.credential_ref is not None:
                authentication = ApiKeyAuthentication(kind="api_key", credential_ref=request.credential_ref)
                if not await computer_api_key(authentication, self._api_keys):
                    raise ConfigurationError("The selected API key is unavailable.", code="model_credential_missing")
            elif env := provider_key_source(spec.provider):
                authentication = ApiKeyAuthentication(kind="api_key", env=env)
            elif reusable := await provider_reusable_model(source.models.values(), spec.provider, self._api_keys):
                assert isinstance(reusable.authentication, ApiKeyAuthentication)
                authentication = reusable.authentication
                if not explicit_base_url:
                    inherited = reusable.model_configuration.get("base_url")
                    if isinstance(inherited, str) and inherited.strip():
                        resolved_base_url = inherited
            else:
                provider_key_prompt = "a Gemini API key" if spec.provider == "google" else "an OpenAI API key"
                raise ConfigurationError(
                    f"Enter {provider_key_prompt} to add this Model.", code="model_credential_missing"
                )
            resource = ModelResource(
                schema_version="1",
                kind="model",
                id=model_id,
                name=spec.name,
                route=spec.route,
                authentication=authentication,
                model_configuration={"base_url": resolved_base_url} if resolved_base_url is not None else {},
            )
            result = await mutate_configuration_source(
                path,
                relative_path,
                ResourceMutationRequest(content=yaml.safe_dump(resource.model_dump(mode="json", exclude_none=True))),
                validate_candidate=self._configurations.validate,
                content_plugin_root=self._content_plugin_root,
            )
            await self._accept_mutation(result)
            choice = computer_model_choice(resource)
            assert choice is not None
            return choice

    async def envd_runtime_status(self) -> EnvdStatus:
        async with self._operation():
            return await self._envd.status()

    async def start_envd(self, *, computer_use: bool = False) -> EnvironmentReadiness:
        async with self._operation():
            if computer_use:
                self._envd.require_computer_use()
            return await self._envd.start(
                "environment-desktop" if computer_use else "environment-envd", self._store.layout.staging
            )

    async def restart_envd(self, *, reinstall: bool = False) -> EnvironmentReadiness:
        async with self._operation():
            self.computer.revoke()
            self._sandbox_ready_paths.clear()
            return await self._envd.start(
                "environment-envd", self._store.layout.staging, restart=True, reinstall=reinstall
            )

    async def stop_envd(self) -> None:
        async with self._operation():
            self.computer.revoke()
            await self._envd.stop()
            self._sandbox_ready_paths.clear()

    async def preflight_environment(
        self, profile_id: LocalProfileId, *, project_path: str | None = None
    ) -> EnvironmentReadiness:
        async with self._operation():
            path = self._store.layout.staging if project_path is None else Path(project_path).expanduser().resolve()
            if profile_id == "environment-desktop":
                self._envd.require_computer_use()
            self._sandbox_ready_paths.discard(path)
            revision = self._envd.readiness_revision
            result = await preflight_environment(
                profile_id,
                path,
                resolve_executable=self._resolve_sandbox_executable,
                protected_roots=(
                    self._store.layout.root,
                    *((self._configuration_path.expanduser().resolve().parent,) if self._configuration_path else ()),
                ),
                # Projectless setup probes only its exact Host-owned staging directory.
                owned_probe_root=self._store.layout.staging if path == self._store.layout.staging else None,
            )
            if revision == self._envd.readiness_revision:
                if profile_id != "environment-native" and project_path is None:
                    self._envd.record_readiness(result)
                if profile_id == "environment-sandbox" and result.ready:
                    self._sandbox_ready_paths.add(path)
            return result

    @staticmethod
    def _builtin_account_provider(provider: str) -> Provider:
        try:
            return Provider(provider)
        except ValueError:
            raise AppStateError("The Model Provider is unavailable.", code="model_provider_unavailable") from None

    def _google_ai_plan(self) -> GoogleAIPlanPlugin:
        registration = self._catalog.model_providers.get(GOOGLE_AI_PLAN)
        if registration is None or not isinstance(registration.plugin, GoogleAIPlanPlugin):
            raise AppStateError("The Google AI Plan provider is unavailable.", code="model_provider_unavailable")
        return registration.plugin

    async def google_ai_plan_client_status(self) -> GoogleAIPlanClientStatus:
        async with self._operation():
            return await self._google_ai_plan().client_status()

    async def update_google_ai_plan_client(self, registration: GoogleAIPlanClient | None) -> GoogleAIPlanClientStatus:
        async with self._operation():
            return await self._google_ai_plan().update_client(registration)

    async def google_ai_plan_inference_status(self) -> GoogleAIPlanInferenceStatus:
        async with self._operation():
            return await self._google_ai_plan().inference_status()

    async def update_google_ai_plan_inference(
        self, changes: GoogleAIPlanInferenceUpdate | None
    ) -> GoogleAIPlanInferenceStatus:
        async with self._operation():
            return await self._google_ai_plan().update_inference(changes)

    async def _inspect_plugin_account(self, provider: str) -> AccountProjection:
        registration = self._catalog.model_providers.get(provider)
        return await PluginAccountStore(
            self.subscription_accounts.root, provider=provider, account_id=f"acct-{provider}-default"
        ).inspect(registration.plugin if registration is not None else None)

    async def inspect_model_account(self, provider: Provider | str) -> AccountProjection:
        async with self._operation():
            if self._catalog.model_providers.get(provider) is not None:
                return await self._inspect_plugin_account(provider)
            return await self._inspect_builtin_model_account(self._builtin_account_provider(provider))

    async def _inspect_builtin_model_account(self, provider: Provider) -> AccountProjection:
        if provider in {Provider.CODEX, Provider.GROK}:
            try:
                account = await self.subscription_accounts.get(f"acct-{provider.value}-default")
            except AccountStoreError:
                pass
            else:
                projection, _ = await self.subscription_usage.inspect(account)
                return projection
        return await self._account(provider).inspect()

    async def login_model_account(
        self,
        provider: Provider | str,
        *,
        allow_account_switch: bool = False,
    ) -> AccountProjection:
        async with self._operation():
            selected = Provider(provider)
            if selected is Provider.COPILOT:
                if self._copilot_login is None:
                    raise AppStateError("No Copilot login flow is registered.", code="model_account_login_unavailable")
                return await self._copilot_account.login(self._copilot_login, allow_account_switch=allow_account_switch)
            account_id = f"acct-{selected.value}-default"
            if selected is Provider.CODEX:
                if self._codex_login is None:
                    raise AppStateError(
                        "No Codex login flow is registered.",
                        code="model_account_login_unavailable",
                    )
                projection = await self.subscription_accounts.login_codex(account_id, self._codex_login)
            else:
                account = self._account(Provider.GROK)
                assert isinstance(account, GrokAccountStore)
                if self._grok_login is None:
                    raise AppStateError(
                        "No Grok login flow is registered.",
                        code="model_account_login_unavailable",
                    )
                projection = await self.subscription_accounts.login_grok(account_id, self._grok_login)
            try:
                await self.subscription_usage.refresh(account_id)
            except AccountStoreError:
                # Credential publication has already succeeded.
                pass
            return projection

    async def logout_model_account(self, provider: Provider | str) -> bool:
        async with self._operation():
            if self._catalog.model_providers.get(provider) is not None or provider in {Provider.CODEX, Provider.GROK}:
                return await self.subscription_accounts.logout(f"acct-{provider}-default")
            return await self._account(self._builtin_account_provider(provider)).logout()

    @asynccontextmanager
    async def live_events(
        self,
        *,
        root_thread_id: str | None = None,
        after: LiveCursor | None = None,
    ) -> AsyncGenerator[LiveSubscription]:
        self._require_ready()
        async with self._live_hub.subscribe(root_thread_id=root_thread_id, after=after) as subscription:
            yield subscription

    @asynccontextmanager
    async def watch_thread(
        self,
        *,
        root_thread_id: str,
        guest: bool = False,
        include_pending_prompt: bool = False,
    ) -> AsyncGenerator[ThreadWatch]:
        self._require_ready()
        async with self._operation():
            selected = await self._threads.get(root_thread_id)
            base_continuation_id = selected.continuation.logical_digest if selected.continuation is not None else None
        async with self._live_hub.subscribe(root_thread_id=root_thread_id, guest=guest) as subscription:
            # The bootstrap belongs to the consumer, not this long-lived generator.
            yield await self._capture_thread_watch(
                root_thread_id,
                base_continuation_id,
                subscription,
                include_pending_prompt=include_pending_prompt and not guest,
            )

    async def _capture_thread_watch(
        self,
        root_thread_id: str,
        base_continuation_id: str | None,
        subscription: LiveSubscription,
        *,
        include_pending_prompt: bool = False,
    ) -> ThreadWatch:
        async with self._operation():
            thread = await self._projections.detail(
                root_thread_id, pending_prompt_scope="owner" if include_pending_prompt else None
            )
            if thread.thread.parent_thread_id is not None:
                raise AppStateError("A focused watch requires a root Thread.", code="child_thread_scoped")
            if thread.continuation_id != base_continuation_id:
                raise LivePresentationError(
                    "The selected history changed during focused bootstrap.", code="live_snapshot_changed"
                )
            root_operation = await self._root_runs.active(root_thread_id)
            selected = await self._threads.get(root_thread_id)
            selected_id = selected.continuation.logical_digest if selected.continuation is not None else None
        cursor = subscription.cursor
        root_stream = subscription.take_root_stream()
        if selected_id != thread.continuation_id or (
            root_stream is not None and not root_stream.includes_continuation(thread.continuation_id)
        ):
            raise LivePresentationError(
                "The selected history changed during focused bootstrap.", code="live_snapshot_changed"
            )
        recent = await self._live_hub.snapshot(
            root_thread_id=root_thread_id, through_sequence=cursor.sequence, max_bytes=128 * 1024
        )
        return ThreadWatch(
            snapshot=ThreadFocusSnapshot(
                epoch=cursor.epoch,
                cutover_sequence=cursor.sequence,
                thread=thread,
                root_operation=root_operation,
                mcp_inputs=await self.mcp_input_requests(root_thread_id),
                tool_executions=await self.tool_executions(root_thread_id),
                recent_events=recent,
                root_stream=root_stream.summary if root_stream is not None else None,
            ),
            events=subscription,
            root_stream=root_stream,
        )

    @asynccontextmanager
    async def summary_events(
        self,
        *,
        after: SummaryCursor | None = None,
    ) -> AsyncGenerator[SummarySubscription]:
        self._require_ready()
        async with self._summary_hub.subscribe(after=after) as subscription:
            yield subscription

    async def _accept_mutation(self, result: ConfigurationMutationResult) -> ConfigurationMutationResult:
        candidate = result.configuration
        path = self._require_configuration_path()
        if await self.subscription_accounts.publish_default_groups(
            path.parent,
            candidate.subscription_group_providers(),
            existing_groups=frozenset(candidate.subscription_groups),
        ):
            result = replace(
                result,
                configuration=await load_harness_ui_configuration(path, content_plugin_root=self._content_plugin_root),
            )
        await self._devices.synchronize_registrations(result.configuration.devices.values())
        expected = await self._store.configurations.current_digest()
        try:
            await self._configurations.accept(
                result.configuration,
                expected_current_digest=expected,
            )
        except HarnessUiError as exc:
            diagnostic_changed = self._replace_candidate_error(exc)
            if diagnostic_changed:
                await self._summary_hub.publish(kind="configuration")
            raise
        self._replace_candidate_error(None)
        self._devices.update_monitoring_sources(result.configuration.devices.values())
        await self._apply_configuration_generation(result.configuration)
        if self._bot is not None:
            await self._bot.reconcile_policy()
            self._bot.signal_inputs()
        self._configuration_fingerprint = await configuration_tree_fingerprint(self._require_configuration_path())
        await self._summary_hub.publish(kind="configuration")
        await self._summary_hub.publish(kind="project")
        return result

    async def mcp_authorization_recipe(self, target: AuthorizationTarget) -> ResolvedMcpRecipe:
        async with self._operation():
            if self._mcp_oauth is None:
                raise OAuthError("MCP OAuth is unavailable.", code="mcp_oauth_unavailable")
            if target.kind == "connector":
                recipe = await self.connectors().oauth_recipe(target.id)
            else:
                source = await self._configurations.current()
                resource = source.mcp_servers.get(target.id) if source else None
                recipe = ResolvedMcpRecipe(server_id=target.id, transport=resource.transport) if resource else None
                if recipe is not None:
                    recipe = await self._mcp_oauth.bind(recipe)
            if (
                recipe is None
                or not isinstance(recipe.transport, McpRemoteTransport)
                or recipe.transport.oauth is None
                or recipe.oauth_binding is None
            ):
                raise OAuthError("This server is not configured for MCP OAuth.", code="mcp_oauth_not_configured")
            return recipe

    async def mcp_authorization_status(self, target: AuthorizationTarget) -> AuthorizationStatus:
        import time

        recipe = await self.mcp_authorization_recipe(target)
        assert self._mcp_oauth is not None and recipe.oauth_binding is not None
        account = await self._mcp_oauth.repository.get(recipe.oauth_binding)
        login = self.mcp_logins.current(account.owner) if self.mcp_logins is not None else None
        if account.refresh_pending:
            return AuthorizationStatus(state="reconnect_required", login=login)
        bundle = account.bundle
        if bundle is None or bundle.tokens is None:
            return AuthorizationStatus(state="disconnected", login=login)
        expired = bundle.expires_at is not None and bundle.expires_at <= time.time()
        state = "expired" if expired and not bundle.tokens.refresh_token else "connected"
        return AuthorizationStatus(
            state=state, login=login, scopes=tuple((bundle.tokens.scope or "").split()), expires_at=bundle.expires_at
        )

    async def start_mcp_authorization(self, target: AuthorizationTarget, origin: str):
        if self.mcp_logins is None:
            raise OAuthError("Start MCP authorization in WebUI.", code="mcp_oauth_webui_required")
        recipe = await self.mcp_authorization_recipe(target)
        result = await self.mcp_logins.start(recipe, origin)
        async with self._configuration_lock:
            source = await self._configurations.current()
            if source is not None:
                await self._retire_mcp_bindings(source)
        return result

    async def disconnect_mcp_authorization(self, target: AuthorizationTarget) -> None:
        recipe = await self.mcp_authorization_recipe(target)
        assert self._mcp_oauth is not None and recipe.oauth_binding is not None
        account = await self._mcp_oauth.repository.get(recipe.oauth_binding)
        if self._mcp_oauth.cancel_logins is not None:
            await self._mcp_oauth.cancel_logins(account.owner)
        current = await self._mcp_oauth.bind(recipe.model_copy(update={"oauth_binding": None}), owner=account.owner)
        assert current.oauth_binding is not None
        await self._mcp_oauth.repository.replace(current.oauth_binding)
        async with self._configuration_lock:
            source = await self._configurations.current()
            if source is not None:
                await self._retire_mcp_bindings(source)
        await self._summary_hub.publish(kind="configuration")

    async def _apply_configuration_generation(self, source: LoadedHarnessUiConfiguration) -> bool:
        previous = self._applied_configuration
        if previous is not None and previous.source_digest == source.source_digest:
            return False
        if previous is not None and (
            (previous.document.webui.computer.enabled and not source.document.webui.computer.enabled)
            or previous.document.webui.computer.native_overlay != source.document.webui.computer.native_overlay
            or previous.document.envd != source.document.envd
        ):
            self.computer.revoke()
        if await self._envd.apply_configuration(source.document.envd):
            self._sandbox_ready_paths.clear()
            self._environment_monitoring.set_poll_interval(self._envd.monitoring_interval_seconds)
        await self._acp_sessions.clear_previews()
        if previous is None or previous.acp_agents != source.acp_agents:
            self._acp_usage_cache.invalidate()
            await self._summary_hub.publish(kind="acp_catalog_reset")
        self._memory_organizer.configuration_changed(source)
        await self._refresh_mcp_configuration(source)
        await self._notify_project_roots_changed(previous, source)
        self._applied_configuration = source
        return True

    async def _notify_project_roots_changed(
        self, previous: LoadedHarnessUiConfiguration | None, current: LoadedHarnessUiConfiguration
    ) -> None:
        if self._mcp_connections is None:
            return
        for thread_id in self._mcp_connections.root_thread_ids():
            thread = await self._store.threads.get(thread_id)
            if thread is None or thread.configuration.working_directory_mode == "custom":
                continue

            async def roots(source: LoadedHarnessUiConfiguration | None, selected: Thread = thread) -> tuple[str, ...]:
                if source is not None:
                    try:
                        return (await self._threads.effective_configuration(selected, generation=source)).local_roots
                    except ThreadError:
                        pass
                return ()

            if await roots(previous) != await roots(current):
                await self._mcp_connections.notify_thread_roots_changed(thread_id)

    async def _refresh_mcp_configuration(self, source: LoadedHarnessUiConfiguration) -> None:
        if self._mcp_connections is not None:
            self._mcp_connections.update_roots_configuration(source.mcp_servers)
        await self._retire_mcp_bindings(source)

    async def _retire_mcp_bindings(self, source: LoadedHarnessUiConfiguration) -> None:
        if self._mcp_oauth is not None:
            await self._mcp_oauth.reconcile(source)
        if self._mcp_connections is not None:
            settings = source.document.webui.mcp_apps
            app_servers = set(settings.servers) if self._mcp_apps is not None and settings.enabled else set()
            host_owned = set(source.document.mcp.host_owned_servers)
            bindings: set[tuple[str, str]] = set()
            for identity, server in source.mcp_servers.items():
                if identity not in host_owned and identity not in app_servers:
                    continue
                recipe = ResolvedMcpRecipe(
                    server_id=identity,
                    transport=server.transport,
                    expose_roots=server.expose_roots,
                    protocol=source.document.mcp.protocol_overrides.get(identity, "auto"),
                )
                if self._mcp_oauth is not None:
                    recipe = await self._mcp_oauth.bind(recipe)
                if identity in app_servers:
                    bindings.add((identity, recipe.binding_key(apps=True)))
                if identity in host_owned:
                    bindings.add((identity, recipe.binding_key(apps=False)))
            self._mcp_connections.retain_bindings(bindings)

        await self._retire_mcp_owners()

    async def _retire_mcp_owners(self) -> None:
        if self._mcp_connections is not None:
            await self._mcp_app_owners.retire_unselected(self._mcp_connections)

    def _replace_candidate_error(self, replacement: HarnessUiError | None) -> bool:
        previous = None if self._candidate_error is None else (self._candidate_error.code, str(self._candidate_error))
        current = None if replacement is None else (replacement.code, str(replacement))
        self._candidate_error = replacement
        return current != previous

    async def subscriptions(self) -> SubscriptionCatalog:
        """Read native accounts and cached usage without contacting providers."""
        async with self._operation():
            providers = (
                *(item.account for item in SUBSCRIPTION_CONNECTIONS if item.account is not None),
                *(plugin_account_connection(item) for item in self._catalog.model_providers.registrations.values()),
            )
            installed = {item.provider for item in providers}
            views = []
            for account in await self.subscription_accounts.list():
                account = await self.subscription_accounts.get(account.id)
                authentication, usage = await self.subscription_usage.inspect(account)
                views.append(
                    SubscriptionAccountView(
                        account=account,
                        provider_installed=account.provider in installed,
                        authentication=authentication,
                        usage=usage,
                    )
                )
            current = await self._configurations.current()
            return SubscriptionCatalog(
                providers=providers,
                accounts=tuple(views),
                groups=tuple(current.subscription_groups.values()) if current else (),
                adoption=await self.subscription_accounts.adoption(),
            )

    async def inspect_subscription_account(self, account_id: str, *, enabled_only: bool = False) -> AccountProjection:
        async with self._operation():
            for provider in self._catalog.model_providers.registrations:
                if account_id == f"acct-{provider}-default":
                    return await self._inspect_plugin_account(provider)
            account = await self.subscription_accounts.get(account_id)
            if enabled_only and not account.enabled:
                raise AccountStoreError(
                    "The subscription account is disabled.", code="account_disabled", provider=account.provider
                )
            authentication, _ = await self.subscription_usage.inspect(account)
            return authentication

    async def create_subscription_account(self, request: SubscriptionAccountCreate) -> SubscriptionAccount:
        async with self._operation():
            if (
                request.provider not in {"codex", "grok"}
                and self._catalog.model_providers.get(request.provider) is None
            ):
                raise AppStateError("The Model Provider is unavailable.", code="model_provider_unavailable")
            return await self.subscription_accounts.create(request.provider, request.name)

    async def update_subscription_account(
        self, account_id: str, request: SubscriptionAccountUpdate
    ) -> SubscriptionAccount:
        async with self._operation():
            return await self.subscription_accounts.update(account_id, name=request.name, enabled=request.enabled)

    async def delete_subscription_account(self, account_id: str) -> None:
        async with self._operation():
            await self.subscription_accounts.delete(account_id)

    async def logout_subscription_account(self, account_id: str) -> bool:
        async with self._operation():
            return await self.subscription_accounts.logout(account_id)

    async def refresh_subscription_usage(self, account_id: str) -> UsageSnapshot:
        async with self._operation():
            return await self.subscription_usage.refresh(account_id, force=True)

    async def copilot_usage(self) -> CopilotUsage:
        """Read the currently selected Copilot account, independently of managed groups."""
        async with self._operation():
            try:
                async with httpx2.AsyncClient(verify=outbound_tls_verify()) as client:
                    return await read_copilot_usage(self._copilot_account, client)
            except (ValueError, ModelAuthenticationError, AccountStoreError):
                raise AppStateError(
                    "Copilot usage could not be read. Check the selected account or try again later.",
                    code="subscription_usage_failed",
                ) from None

    async def codex_usage(self, account_id: str = "acct-codex-default") -> CodexUsage:
        """Explicitly inspect a selected account's windows and reset vouchers."""
        async with self._operation():
            native = await self.subscription_accounts.get(account_id)
            account = self.subscription_accounts.store(native)
            if not isinstance(account, CodexAccountStore):
                raise AppStateError(
                    "Reset vouchers require a Codex subscription account.", code="subscription_provider_mismatch"
                )
            try:
                async with httpx2.AsyncClient(verify=outbound_tls_verify()) as client:
                    return await CodexUsageClient(
                        account, client, expected_account_id=native.upstream_account_id
                    ).read()
            except UsageSignInRequired as exc:
                await self.subscription_usage.mark_reauthenticate(native, exc)
                raise AppStateError(str(exc), code="subscription_usage_failed") from None
            except ValueError as exc:
                raise AppStateError(str(exc), code="subscription_usage_failed") from None

    async def redeem_codex_reset(self, request: ResetRequest, account_id: str = "acct-codex-default") -> ResetResult:
        """Consume the explicitly selected voucher on the confirmed native account."""
        async with self._operation():
            native = await self.subscription_accounts.get(account_id)
            account = self.subscription_accounts.store(native)
            if not isinstance(account, CodexAccountStore):
                raise AppStateError(
                    "Reset vouchers require a Codex subscription account.", code="subscription_provider_mismatch"
                )
            if native.upstream_account_id != request.account_id:
                raise AppStateError(
                    "The reset confirmation does not match the selected account.",
                    code="subscription_reset_identity_mismatch",
                )
            async with httpx2.AsyncClient(verify=outbound_tls_verify()) as client:
                usage_client = CodexUsageClient(account, client, expected_account_id=request.account_id)
                try:
                    result = await usage_client.redeem(request)
                except UsageSignInRequired as exc:
                    await self.subscription_usage.mark_reauthenticate(native, exc)
                    raise AppStateError(str(exc), code="subscription_reset_unconfirmed") from None
                except ValueError as exc:
                    if usage_client.grant_rejection is not None:
                        await self.subscription_usage.mark_reauthenticate(native, usage_client.grant_rejection)
                    raise AppStateError(str(exc), code="subscription_reset_unconfirmed") from None
            # A confirmed redemption stays successful even if a concurrent logout
            # prevents updating its advisory usage snapshot.
            try:
                if usage_client.grant_rejection is not None:
                    await self.subscription_usage.mark_reauthenticate(native, usage_client.grant_rejection)
                else:
                    await self.subscription_usage.refresh(account_id, force=True)
            except AccountStoreError:
                pass
            return result

    def _account(
        self, provider: Provider
    ) -> ChatGPTAccountStore | CodexAccountStore | GrokAccountStore | CopilotAccountStore:
        if provider is Provider.CHATGPT:
            return self._chatgpt_account
        if provider is Provider.COPILOT:
            return self._copilot_account
        if provider is Provider.CODEX:
            if self._codex_account is None:
                if self._codex_account_error is not None:
                    raise self._codex_account_error
                raise AppStateError("Codex account store is unavailable.", code="model_account_integration_unavailable")
            return self._codex_account
        if self._grok_account is None:
            if self._grok_account_error is not None:
                raise self._grok_account_error
            raise AppStateError(
                "The Grok compatible account scope is not configured.",
                code="model_account_integration_unavailable",
            )
        return self._grok_account

    def _require_configuration_path(self) -> Path:
        if self._configuration_path is None:
            raise AppStateError(
                "This App lifetime has no editable configuration path.",
                code="configuration_path_unavailable",
            )
        return self._configuration_path

    @asynccontextmanager
    async def _operation(self) -> AsyncGenerator[None]:
        scope = CancelScope()
        async with self._operation_lock:
            self._require_ready()
            if not self._operation_scopes:
                self._operations_idle = Event()
            self._operation_scopes.add(scope)
        cancelled_by_shutdown = False
        try:
            with scope:
                yield
            cancelled_by_shutdown = scope.cancel_called
        finally:
            with CancelScope(shield=True):
                async with self._operation_lock:
                    self._operation_scopes.discard(scope)
                    if not self._operation_scopes:
                        self._operations_idle.set()
        if cancelled_by_shutdown:
            raise AppStateError(
                "Harness UI operation was cancelled during App shutdown.",
                code="app_stopping",
            )

    async def _stop(self, *, graceful: bool = False) -> None:
        self.shutdown.begin(self._settings.shutdown_timeout_seconds)
        self.shutdown.enter("stopping admission and human input")
        async with self._operation_lock:
            if self._state is not AppState.ready:
                return
            self._state = AppState.stopping
        self._tool_executions.stop()
        if self._connectors is not None:
            await self._connectors.stop()
        if self._browsers is not None:
            self._browsers.handback.stop()
        self._memory_organizer.stop()
        await self._root_runs.seal_admission()
        if self._mcp_inputs is not None:
            await self._mcp_inputs.close()
        if self._voice is not None:
            await self._voice.stop()

        self.shutdown.enter("draining admission fences")
        with self.shutdown.grace() as admission:
            await self._root_runs.drain_admission()
        if admission.cancel_called:
            self._cancel_operations()
            # Captures can shield persistence. Join them while storage is open;
            # the expired budget must not be renewed for later phases.
            self.shutdown.enter("joining admission cleanup after cancellation")
            await self._root_runs.drain_admission()
        if graceful:
            self.shutdown.enter("saving restart boundaries")
            await self._restart.drain(self.shutdown.remaining, shutdown=self.shutdown)
        await self._subagent_operator.stop_admission()
        if self._compaction is not None:
            await self._compaction.stop_admission()

        self.shutdown.enter("draining App operations")
        with self.shutdown.grace():
            await self._operations_idle.wait()
        self._cancel_operations()
        # Signal retained readers before joining any Run or Shell supervisor.
        self._tool_executions.runtime.begin_close(preserve_recoverable=True)
        self.shutdown.enter("joining App operations")
        await self._operations_idle.wait()

    def _cancel_operations(self) -> None:
        for scope in tuple(self._operation_scopes):
            scope.cancel()

    async def _close_collaborators(self) -> None:
        await self._sides.shutdown()
        self.shutdown.begin(self._settings.shutdown_timeout_seconds)
        self._tool_executions.runtime.begin_close(preserve_recoverable=True)
        if self._mcp_inputs is not None:
            await self._mcp_inputs.close()
        self._page_presence.close()
        for draft in self._shared_drafts.values():
            draft.close()
        self._shared_drafts.clear()
        for draft in self._new_shared_drafts.values():
            draft.close()
        self._new_shared_drafts.clear()
        self._new_draft_summary_state.clear()
        try:
            try:
                self.shutdown.enter("closing native terminal sessions")
                await self._host_terminal.close()
            finally:
                self.shutdown.enter("joining root Runs")
                await self._root_runs.close(timeout_seconds=self.shutdown.remaining, shutdown=self.shutdown)
        finally:
            try:
                self.shutdown.enter("joining child Runs")
                await self._subagent_operator.close(timeout_seconds=self.shutdown.remaining, shutdown=self.shutdown)
            finally:
                self.shutdown.enter("closing compaction and retained tools")
                with CancelScope(shield=True):
                    if self._compaction is not None:
                        await self._compaction.close()
                    try:
                        await self._tool_executions.close(timeout_seconds=0)
                    finally:
                        try:
                            await self._live_hub.close()
                        finally:
                            await self._summary_hub.close()

    def _require_ready(self) -> None:
        if self._state is not AppState.ready:
            raise AppStateError(
                "Harness UI App is not accepting commands.",
                code="app_not_ready",
                details={"state": self._state.value},
            )


def _raise_startup_model_error(error: HarnessUiError | None) -> None:
    if error is None or error.code not in {"configuration_model_missing", "capability_model_missing"}:
        return
    get_logger(__name__).error(
        "Startup aborted: %s [code=%s, path=%s, field=%s, model_id=%s]",
        error,
        error.code,
        error.details.get("path"),
        error.details.get("field"),
        error.details.get("model_id"),
    )
    raise error


@asynccontextmanager
async def open_harness_ui_app(
    settings: HarnessUiSettings,
    *,
    configuration_path: Path | None = None,
    host_mode: Literal["local", "webui"] = "local",
    app_host: AppHost | None = None,
    mcp_input_enabled: bool = False,
    unattended: bool = False,
    share_computer: bool | None = None,
    browser_no_sandbox: bool = False,
    configuration_error: ConfigurationError | None = None,
    codex_login: CodexLoginCallback | None = None,
    grok_scope: str | None = None,
    grok_refresh: Callable[[GrokCredentials], Awaitable[GrokCredentials]] | None = None,
    grok_login: GrokLoginCallback | None = None,
    copilot_login: CopilotLoginCallback | None = None,
    integrations: HarnessUiIntegrations | None = None,
    instrumentation: HarnessInstrumentation | Literal["environment"] | None = "environment",
) -> AsyncGenerator[HarnessUiApp]:
    """Start, expose, and close one complete process-local App lifetime."""

    app: HarnessUiApp | None = None
    operator: HarnessUiSubagentOperator | None = None
    try:
        async with (
            open_observation(
                instrumentation, shutdown_timeout_seconds=settings.shutdown_timeout_seconds
            ) as observation,
            open_local_store(settings.storage) as store,
            AsyncExitStack() as resources,
        ):
            automation_owned = False
            if host_mode == "webui":
                from a13n_harness_ui.connectors.ownership import automation_owner

                automation_owned = await resources.enter_async_context(automation_owner(store.layout.root))
            if settings.pricing_auto_update:
                resources.enter_context(prices.update_in_background())
            subscription_accounts = SubscriptionAccounts(store.layout.root)
            selected_integrations = integrations or HarnessUiIntegrations()
            catalog = HarnessUiExtensionCatalog(
                host_model_providers=selected_integrations.model_providers,
                provider_plugins=settings.provider_plugins,
                host_capabilities=dict(selected_integrations.capabilities),
                host_providers=selected_integrations.environment_providers,
                host_adapters=selected_integrations.environment_adapters,
                host_plugin_factories=selected_integrations.harness_plugin_factories,
                host_run_extension_factories=(selected_integrations.environment_run_extension_factories),
            )
            google_ai_plan = catalog.model_providers.get(GOOGLE_AI_PLAN)
            if google_ai_plan is not None and isinstance(google_ai_plan.plugin, GoogleAIPlanPlugin):
                google_ai_plan.plugin.bind_store(subscription_accounts.root)
            resolver = AgentCompositionResolver(catalog, host_mode=host_mode)
            configurations = CompositionAcceptanceService(store, resolver)
            mcp_oauth = McpOAuth(
                store.mcp_oauth,
                store.layout.root,
                configuration_path.expanduser().resolve().parent if configuration_path else store.layout.root,
            )
            mcp_logins = None
            if host_mode == "webui":
                from a13n_harness_ui.mcp_oauth.login import Logins

                mcp_logins = Logins(mcp_oauth)
            if mcp_logins is not None:
                resources.push_async_callback(mcp_logins.close)
            compositions = RunCompositionService(store, resolver, configurations, oauth=mcp_oauth)
            candidate_error: HarnessUiError | None = configuration_error
            candidate: LoadedHarnessUiConfiguration | None = None
            if configuration_path is not None and configuration_path.exists():
                try:
                    candidate = await load_harness_ui_configuration(
                        configuration_path,
                        content_plugin_root=store.layout.content_plugins,
                    )
                    candidate_error = None
                except HarnessUiError as exc:
                    candidate_error = exc
            await subscription_accounts.adopt_once(
                configuration_path.expanduser().resolve().parent if configuration_path is not None else None,
                grok_scope=grok_scope,
                existing_groups=frozenset(candidate.subscription_groups) if candidate else frozenset(),
                group_providers=candidate.subscription_group_providers() if candidate is not None else frozenset(),
            )
            if candidate is not None and configuration_path is not None:
                candidate = await load_harness_ui_configuration(
                    configuration_path, content_plugin_root=store.layout.content_plugins
                )
            _raise_startup_model_error(candidate_error)
            while await store.threads.has_legacy_working_directories():
                accepted = await configurations.current()
                if await store.threads.backfill_working_directories(
                    generation_digest=accepted.source_digest if accepted is not None else None,
                    projects={}
                    if accepted is None
                    else {
                        project_id: project_working_directories(project)
                        for project_id, project in accepted.projects.items()
                    },
                ):
                    break
            current_digest = await store.configurations.current_digest()
            if candidate is not None:
                try:
                    await configurations.accept(
                        candidate,
                        expected_current_digest=current_digest,
                    )
                except HarnessUiError as exc:
                    _raise_startup_model_error(exc)
                    if current_digest is None:
                        raise
                    candidate_error = exc
            elif current_digest is None and candidate_error is None:
                content_plugins = await ContentPluginStore(store.layout.content_plugins).list()
                empty = empty_harness_ui_configuration(content_plugins)
                await configurations.accept(empty, expected_current_digest=None)

            runtime_configuration = await configurations.current()
            app_plugins = await to_thread.run_sync(
                lambda: AppPluginCatalog.discover(
                    runtime_configuration.document.app_plugins
                    if runtime_configuration is not None
                    else AppPluginConfiguration(),
                    configuration_root=configuration_path.expanduser().resolve().parent if configuration_path else None,
                    host=app_host or ("webui" if host_mode == "webui" else "embedded"),
                )
            )
            compositions.app_plugins = app_plugins
            envd = EnvdRuntimeManager(
                settings=settings.envd_runtime,
                configuration=None if runtime_configuration is None else runtime_configuration.document.envd,
                computer_use_allowed=share_computer is not False,
                runtime_parent=store.layout.runtimes,
                protected_roots=(
                    store.layout.root,
                    *((configuration_path.expanduser().resolve().parent,) if configuration_path else ()),
                ),
            )
            resources.push_async_callback(envd.close)
            environment_reconstructor = EnvironmentSnapshotReconstructor(
                catalog=catalog,
                envd=envd,
                runtime_factories=selected_integrations.provider_runtime_factories,
            )
            thread_files = ThreadFiles(store.layout.root, retention_seconds=settings.storage.scratch_retention_seconds)
            draft_files = ThreadFiles(
                store.layout.root,
                namespace="drafts",
                retention_seconds=30 * 86400,
            )
            devices = DeviceConnections(api_keys=ApiKeyStore(store.layout.root / "auth.json"))
            resources.push_async_callback(devices.close)
            device_configuration = await configurations.current()
            if device_configuration is not None:
                devices.update_monitoring_sources(device_configuration.devices.values())
                await devices.synchronize_registrations(device_configuration.devices.values())

            def monitoring_sources() -> Iterable[MonitoringSource]:
                return chain(
                    devices.monitoring_sources(),
                    environment_reconstructor.monitoring_sources(),
                )

            environment_monitoring = EnvironmentMonitoring(
                monitoring_sources, poll_seconds=envd.monitoring_interval_seconds
            )
            environment_service = EnvironmentRunService(
                store,
                environment_reconstructor,
                devices=devices,
                thread_files=thread_files,
                configuration_root=configuration_path.expanduser().resolve().parent
                if configuration_path is not None
                else None,
            )
            resources.push_async_callback(environment_service.close)
            live_hub = HarnessUiLiveHub()
            summary_hub = HarnessUiSummaryHub(epoch=live_hub.epoch)

            async def input_changed(thread_id: str) -> None:
                thread = await store.threads.get(thread_id)
                while thread is not None and thread.parent_thread_id is not None:
                    thread = await store.threads.get(thread.parent_thread_id)
                await summary_hub.publish(kind="thread", thread_id=thread.thread_id if thread else thread_id)

            mcp_inputs = (
                Inputs(input_changed) if not unattended and (host_mode == "webui" or mcp_input_enabled) else None
            )

            async def mcp_local_roots_for_thread(thread_id: str) -> tuple[str, ...]:
                thread = await store.threads.get(thread_id)
                if thread is not None:
                    try:
                        return (await threads.effective_configuration(thread)).local_roots
                    except ThreadError:
                        pass
                return ()

            connection_registry = HostConnections
            if host_mode == "webui":
                from a13n_harness_ui.mcp_apps.connections import Connections as AppConnections

                connection_registry = AppConnections
            mcp_connections = connection_registry(
                input_handler=mcp_inputs,
                local_roots_for_thread=mcp_local_roots_for_thread,
                cleanup_timeout_seconds=settings.shutdown_timeout_seconds,
            )
            if device_configuration is not None:
                mcp_connections.update_roots_configuration(device_configuration.mcp_servers)
            resources.push_async_callback(mcp_connections.close)
            app_connections = None
            mcp_apps = None
            if host_mode == "webui":
                from a13n_harness_ui.mcp_apps.snapshots import AppSnapshots

                assert isinstance(mcp_connections, AppConnections)
                app_connections = mcp_connections
                mcp_apps = AppSnapshots(store.objects, app_connections)
            compaction = BackgroundCompaction(store.compactions, store.layout.root)
            resources.push_async_callback(compaction.close)

            reconstruction_root = (
                configuration_path.expanduser().resolve().parent if configuration_path is not None else None
            )

            @cache
            def agent_reconstructor() -> AgentReconstructor:
                from a13n_harness_ui.composition.reconstruction import AgentReconstructor

                return AgentReconstructor(
                    catalog,
                    mcp_apps=app_connections,
                    mcp_connections=mcp_connections,
                    mcp_oauth=mcp_oauth,
                    app_plugins=app_plugins,
                    instrumentation=observation.instrumentation,
                    api_keys=ApiKeyStore(store.layout.root / "auth.json"),
                    configuration_root=reconstruction_root,
                )

            cleanup_timeout = min(
                settings.shutdown_timeout_seconds,
                settings.storage.cleanup_timeout_seconds,
            )
            codex_account_error: AccountStoreError | None = None
            try:
                codex_account = subscription_accounts.store(await subscription_accounts.get("acct-codex-default"))
                assert isinstance(codex_account, CodexAccountStore)
            except AccountStoreError as exc:
                codex_account = None
                codex_account_error = exc
            grok_account_error: AccountStoreError | None = None
            try:
                grok_account = subscription_accounts.store(await subscription_accounts.get("acct-grok-default"))
                assert isinstance(grok_account, GrokAccountStore)
            except AccountStoreError as exc:
                grok_account = None
                grok_account_error = exc
            copilot_account = CopilotAccountStore(store.layout.root / "oauth" / "copilot.json")
            chatgpt_account = ChatGPTAccountStore(store.layout.root / "auth.json")
            subscription_sources: dict[str, SubscriptionSource] = {
                "chatgpt_subscription": ChatGPTSubscriptionSource(create_source=chatgpt_account.source),
                "copilot_subscription": CopilotSubscriptionSource(source=copilot_account),
            }
            managed_source = ManagedSubscriptionSource(
                subscription_accounts,
                SubscriptionUsage(subscription_accounts, model_providers=catalog.model_providers),
                grok_refresh=grok_refresh,
            )
            plugin_sources: dict[str, SubscriptionSource] = {
                f"plugin_subscription:{key}": PluginSubscriptionSource(managed_source, item)
                for key, item in catalog.model_providers.registrations.items()
            }
            subscription_sources.update(plugin_sources)
            subscription_sources["codex_subscription"] = managed_source
            subscription_sources["grok_subscription"] = managed_source

            mcp_operations = None
            if mcp_apps is not None and configuration_path is not None:
                from a13n_harness_ui.mcp_apps.operations import AppOperations

                mcp_operations = AppOperations(
                    mcp_apps,
                    CurrentOwners(store, configurations, resolver),
                    configuration_path.expanduser().resolve().parent,
                    oauth=mcp_oauth,
                )
                # Drain admitted operations while their MCP transports and store still exist.
                resources.push_async_callback(mcp_operations.close)

            restart_coordinator = GracefulRestart(store.restarts, enabled=host_mode == "webui" and automation_owned)

            async def recover_mcp(composition: ResolvedRunComposition, execution: StoredToolExecution) -> object:
                from a13n_harness_ui.mcp_adapters import recover_mcp_task

                return await recover_mcp_task(mcp_connections, reconstruction_root, mcp_oauth, composition, execution)

            tool_executions = ToolExecutions(
                store.tool_executions,
                environments=environment_service,
                recover_mcp=recover_mcp,
            )
            operator = HarnessUiSubagentOperator(
                unattended=unattended,
                tool_executions=tool_executions,
                mcp_apps=mcp_apps,
                thread_files=thread_files,
                restart_coordinator=restart_coordinator,
                observation=observation,
                store=store,
                configurations=configurations,
                compositions=compositions,
                agent_reconstructor=agent_reconstructor,
                environment_service=environment_service,
                subscription_sources=subscription_sources,
                live_hub=live_hub,
                summary_hub=summary_hub,
                cleanup_timeout_seconds=cleanup_timeout,
            )

            async def thread_directories_changed(
                thread_id: str, roots_changed: bool, directories_changed: bool
            ) -> None:
                if roots_changed:
                    await mcp_connections.notify_thread_roots_changed(thread_id)
                followers = await store.threads.directory_followers(thread_id) if directories_changed else ()
                for worker_id in followers:
                    if roots_changed:
                        await mcp_connections.notify_thread_roots_changed(worker_id)
                    await summary_hub.publish(kind="thread", thread_id=worker_id)
                    await summary_hub.publish(kind="thread_links", thread_id=worker_id)
                    await summary_hub.publish(kind="acp_options", thread_id=worker_id)
                await summary_hub.publish(kind="thread_links", thread_id=thread_id)

            threads = ThreadService(
                store=store,
                configurations=configurations,
                directories_changed=thread_directories_changed,
                configuration_root=configuration_path.expanduser().resolve().parent if configuration_path else None,
            )

            async def authorize_browser(thread_id: str) -> None:
                if host_mode != "webui" or not share_computer:
                    raise HarnessUiError("Host browser access is disabled.", code="browser_disabled")
                thread = await threads.require_interactive(thread_id)
                if thread.parent_thread_id is not None or thread.memory_scope is not None or thread.archived:
                    raise HarnessUiError(
                        "Browser requires an active root conversation.", code="browser_thread_unavailable"
                    )
                # Agent Environment authority is captured by RootRunAdmission.
                # Next-Run defaults do not revoke or expand the current Run.

            browsers = HostBrowsers(
                root=settings.storage.data_root / "browsers",
                available=not unattended and host_mode == "webui" and share_computer is True,
                authorize=authorize_browser,
                no_sandbox=browser_no_sandbox,
                configuration=None if runtime_configuration is None else runtime_configuration.document.browser,
                api_keys=ApiKeyStore(store.layout.root / "auth.json"),
            )
            resources.push_async_callback(browsers.close)
            work = ThreadWorkService(store, summary_hub, operator.active_execution_ids)

            async def prediction_eligible(
                thread_id: str, continuation_id: str, execution_id: str, kind: PredictionSource
            ) -> bool:
                assert app is not None
                return await app._prediction_eligible(thread_id, continuation_id, execution_id, kind)

            async def publish_prediction(
                thread_id: str, continuation_id: str, execution_id: str, text: str, kind: PredictionSource
            ) -> None:
                assert app is not None
                await app._publish_input_prediction(thread_id, continuation_id, execution_id, text, kind)

            async def predict_acp(context: PluginPostRunContext) -> str | None:
                assert app is not None
                return await app._predict_acp_input(context)

            async def carry_prediction(
                thread_id: str, continuation_id: str, execution_id: str, previous: str, kind: PredictionSource
            ) -> bool:
                assert app is not None
                return await app._publish_input_prediction(
                    thread_id, continuation_id, execution_id, None, kind, previous_continuation_id=previous
                )

            root_executor = RootRunExecutor(
                acp_inputs=mcp_inputs,
                unattended=unattended,
                input_prediction=InputPredictionPlugin(
                    prediction_eligible, publish_prediction, predict_acp, carry_prediction
                )
                if host_mode == "webui"
                else None,
                browsers=browsers,
                device_browsers=devices.browsers,
                compaction=compaction,
                tool_executions=tool_executions,
                mcp_apps=mcp_apps,
                restart_coordinator=restart_coordinator,
                work=work,
                store=store,
                threads=threads,
                configurations=configurations,
                compositions=compositions,
                agent_reconstructor=agent_reconstructor,
                environment_service=environment_service,
                subagent_operator=operator,
                subscription_sources=subscription_sources,
                live_hub=live_hub,
                summary_hub=summary_hub,
                cleanup_timeout_seconds=cleanup_timeout,
                thread_files=thread_files,
            )
            resources.push_async_callback(root_executor.acp_sessions.close)
            web_push = None
            if host_mode == "webui":
                push_client = await resources.enter_async_context(
                    httpx2.AsyncClient(verify=outbound_tls_verify(), timeout=10, follow_redirects=False)
                )
                web_push = WebPush(store, push_client)

            async def run_memory(organization: MemoryOrganizationRun) -> RunUsageSummary:
                model_id = organization.source.memory_organization_model_id
                assert model_id is not None
                scope = organization.scope
                thread = await threads.memory_thread(
                    scope=scope.key,
                    project_id=scope.key.removeprefix("project:") if scope.name == "project" else None,
                    model_id=model_id,
                )
                receipt = await root_runs.submit_organization(thread.thread_id, organization)
                try:
                    operation = await root_runs.wait(receipt.receipt_id)
                except BaseException:
                    # Retain the scope lock until shared execution has joined, even
                    # when disable/deadline/shutdown cancels the opportunity owner.
                    with CancelScope(shield=True):
                        await root_runs.cancel(receipt_id=receipt.receipt_id)
                        await root_runs.wait(receipt.receipt_id)
                    raise
                if operation.status is not RootOperationStatus.completed or operation.outcome is None:
                    raise ThreadError("Memory organization did not complete.", code="memory_organization_failed")
                return TypeAdapter(RunUsageSummary).validate_python(operation.outcome.execution.usage or {})

            memory_organizer = MemoryOrganizer(
                configuration_root=configuration_path.expanduser().resolve().parent if configuration_path else None,
                current=configurations.current,
                run=run_memory,
                webui=host_mode == "webui",
            )

            async def notify_settled(project_id: str | None, operation: RootOperationView) -> None:
                try:
                    await thread_tools.on_operation_settled(project_id, operation)
                except Exception:
                    log_callback_failure(operation, "worker_settled")
                if app is not None and app._voice is not None:
                    try:
                        await app._voice.executor_settled(operation)
                    except Exception:
                        log_callback_failure(operation, "voice_settled")

            async def has_pending_followups(thread_id: str) -> bool:
                return await thread_tools.has_pending_followups(thread_id)

            async def human_admitted(admission: RootRunAdmission, operation: RootOperationView) -> None:
                try:
                    await thread_tools.notify_worker_admitted(admission, operation)
                except Exception:
                    log_callback_failure(operation, "worker_admitted")
                if app is not None:
                    try:
                        await app._title_new_chat(admission)
                    except Exception:
                        log_callback_failure(operation, "title_admitted")

            def log_callback_failure(operation: RootOperationView, callback: str) -> None:
                get_logger(__name__).warning(
                    "Root operation callback failed",
                    extra={"receipt_id": operation.receipt.receipt_id, "callback": callback},
                    exc_info=True,
                )

            root_runs = RootRunCoordinator(
                root_executor,
                tool_executions=tool_executions,
                browser_handback=browsers.handback,
                restart_coordinator=restart_coordinator,
                notify=web_push.enqueue if web_push is not None else None,
                on_input_admitted=memory_organizer.offer if host_mode == "webui" else None,
                on_human_admitted=human_admitted if host_mode == "webui" else None,
                on_settled=notify_settled if host_mode == "webui" else None,
                has_pending_followups=has_pending_followups if host_mode == "webui" else None,
                summary_hub=summary_hub,
                live_hub=live_hub,
                observation=observation,
                touch_thread=store.threads.touch,
                save_execution=store.threads.save_execution,
                interaction_timeouts=host_mode == "webui",
                schedules=store.schedules,
            )
            projections = ThreadProjectionService(
                store=store,
                configurations=configurations,
                acp_sessions=root_executor.acp_sessions,
                thread_files=thread_files,
                root_activity=root_runs.activity,
                root_activities=root_runs.activities,
                active_thread_ids=root_runs.active_thread_ids,
                is_waiting_goal=root_runs.is_waiting_goal,
                retention_busy=tool_executions.busy_thread_ids,
                retention_pending_delivery=root_runs.has_pending_retention_delivery,
            )
            host_git = HostGit(enabled=share_computer is True)
            thread_links = ThreadLinks(
                store.threads,
                host_git,
                resolve_configuration=threads.effective_configuration,
                changed=lambda thread_id: summary_hub.publish_nowait(kind="thread_links", thread_id=thread_id),
            )
            terminal_projections = TerminalProjectionService(
                thread_links=thread_links,
                thread_service=threads,
                store=store,
                configurations=configurations,
                threads=projections,
                root_runs=root_runs,
                children=operator,
                configuration_path=configuration_path,
                environments=environment_service,
                resolver=resolver,
            )

            async def rediscover_accounts() -> tuple[
                CodexAccountStore | None, GrokAccountStore | None, dict[Provider, AccountStoreError]
            ]:
                errors: dict[Provider, AccountStoreError] = {}
                sources: dict[str, SubscriptionSource] = {
                    "chatgpt_subscription": ChatGPTSubscriptionSource(create_source=chatgpt_account.source),
                    "copilot_subscription": CopilotSubscriptionSource(source=copilot_account),
                }
                discovered_codex: CodexAccountStore | None = None
                discovered_grok: GrokAccountStore | None = None
                try:
                    native_codex = subscription_accounts.store(await subscription_accounts.get("acct-codex-default"))
                    assert isinstance(native_codex, CodexAccountStore)
                    discovered_codex = native_codex
                except AccountStoreError as exc:
                    errors[Provider.CODEX] = exc
                try:
                    native_grok = subscription_accounts.store(await subscription_accounts.get("acct-grok-default"))
                    assert isinstance(native_grok, GrokAccountStore)
                    discovered_grok = native_grok
                except AccountStoreError as exc:
                    errors[Provider.GROK] = exc
                sources["codex_subscription"] = managed_source
                sources["grok_subscription"] = managed_source
                sources.update(plugin_sources)
                root_executor.replace_subscription_sources(sources)
                operator.replace_subscription_sources(sources)
                return discovered_codex, discovered_grok, errors

            app = HarnessUiApp(
                settings,
                store,
                host=app_host or ("webui" if host_mode == "webui" else "embedded"),
                mcp_apps=mcp_apps,
                mcp_operations=mcp_operations,
                mcp_connections=mcp_connections,
                mcp_inputs=mcp_inputs,
                mcp_oauth=mcp_oauth,
                mcp_logins=mcp_logins,
                configuration_path=configuration_path,
                catalog=catalog,
                app_plugins=app_plugins,
                configurations=configurations,
                threads=threads,
                projections=projections,
                terminal_projections=terminal_projections,
                host_git=host_git,
                thread_links=thread_links,
                work=work,
                root_runs=root_runs,
                root_executor=root_executor,
                acp_sessions=root_executor.acp_sessions,
                tool_executions=tool_executions,
                thread_files=thread_files,
                draft_files=draft_files,
                subagent_operator=operator,
                live_hub=live_hub,
                summary_hub=summary_hub,
                copilot_account=copilot_account,
                chatgpt_account=chatgpt_account,
                copilot_login=copilot_login,
                codex_account=codex_account,
                codex_account_error=codex_account_error,
                rediscover_accounts=rediscover_accounts,
                resolve_sandbox_executable=environment_reconstructor.resolve_sandbox_executable,
                envd=envd,
                devices=devices,
                environment_monitoring=environment_monitoring,
                grok_account=grok_account,
                grok_account_error=grok_account_error,
                codex_login=codex_login,
                grok_login=grok_login,
                subscription_sources=subscription_sources,
                candidate_error=candidate_error,
                browsers=browsers,
                share_computer=share_computer is True,
                web_push=web_push,
                compaction=compaction,
                memory_organizer=memory_organizer,
                restart_coordinator=restart_coordinator,
            )
            accepted_source = await configurations.current()
            app._applied_configuration = accepted_source
            if accepted_source is not None:
                await mcp_oauth.reconcile(accepted_source)
            if host_mode == "webui":
                app._bot = BotController(
                    store=store,
                    threads=threads,
                    configurations=configurations,
                    runs=root_runs,
                    projections=projections,
                    summaries=summary_hub,
                    files=thread_files,
                    prepare_input=lambda prompt: app._prepare_input(BOT_THREAD_ID, prompt, ()),
                    notify=web_push.enqueue if web_push is not None else None,
                )
                root_executor.set_bot_display_publisher(app._bot.publish_display)

                async def delete_scheduled_thread(thread_id: str, version: int) -> None:
                    assert app is not None
                    await app.delete_thread(thread_id=thread_id, expected_version=version, schedule_cleanup=True)

                app._schedules = ScheduleController(
                    store=store,
                    configurations=configurations,
                    threads=threads,
                    projections=projections,
                    runs=root_runs,
                    summaries=summary_hub,
                    bot=app._bot,
                    delete_thread=delete_scheduled_thread,
                    owned=automation_owned,
                )
                root_runs.schedule_tools = app._schedules.capabilities
                root_executor.acp_schedule_catalog = app._schedules.root_capabilities
                root_runs.schedule_cleanup = app._schedules.queue_cleanup
                from pydantic_ai.capabilities import CombinedCapability

                from a13n_harness_ui.connectors.capability import connector_capability
                from a13n_harness_ui.connectors.catalog import Catalog as ConnectorCatalog

                async def connector_changed() -> None:
                    await summary_hub.publish(kind="configuration")

                app._connectors = Connectors(
                    store,
                    ConnectorCatalog(selected_integrations.connectors),
                    owned=automation_owned,
                    signal=app._bot.signal_inputs,
                    changed=connector_changed,
                    offer_changed=lambda thread_id: summary_hub.publish_nowait(
                        kind="connector_offers", thread_id=thread_id
                    ),
                    oauth=mcp_oauth,
                )
                compositions.connector_capture = app._connectors.capture
                if configuration_path is not None:
                    app._voice = VoiceController(
                        configuration_root=configuration_path.expanduser().resolve().parent,
                        configurations=configurations,
                        threads=threads,
                        store=store,
                        root_runs=root_runs,
                        projections=projections,
                        model=app._voice_model,
                    )
                app._inbox = InboxController(
                    store=store,
                    projections=projections,
                    root_runs=root_runs,
                    summaries=summary_hub,
                    auto_mark_read=app._inbox_auto_mark_read,
                    notify=web_push.enqueue if web_push is not None else None,
                )
                thread_tools = ThreadToolController(
                    threads=store.threads,
                    projections=projections,
                    root_runs=root_runs,
                    create_thread=app.create_thread,
                    configurations=configurations,
                    inspect_configuration=app.inspect_thread_configuration,
                    voice=app._voice,
                    bot=app._bot,
                    create_project=app.create_project,
                    read_project_memory=app.read_project_memory,
                    inbox=app._inbox,
                )
                app._thread_tools = thread_tools
                root_executor.set_root_capability_factory(
                    lambda composition: CombinedCapability(
                        [
                            ThreadCollaborationCapability(
                                controller=thread_tools, source_thread_id=composition.thread_id, composition=composition
                            ),
                            *(
                                [
                                    ThreadLinksCapability(
                                        links=app._thread_links,
                                        thread_id=composition.thread_id,
                                        allow_host_git=composition.environment_profile.profile_id
                                        == "environment-native",
                                    )
                                ]
                                if composition.root.source_kind not in {"live", "memory"}
                                else []
                            ),
                            *(
                                [
                                    connector_capability(
                                        app.connectors(),
                                        thread_id=composition.thread_id,
                                        captures=composition.connectors,
                                        bot=app.bot(),
                                    )
                                ]
                                if composition.root.source_kind not in {"live", "memory", "computer"}
                                else []
                            ),
                        ]
                    )
                )
            connector_resources = create_task_group()
            await connector_resources.__aenter__()
            # Join owned controller tasks without feeding an unrelated surface
            # failure through a second TaskGroup exception boundary.
            resources.push_async_callback(connector_resources.__aexit__, None, None, None)
            if app._connectors is not None:
                resources.push_async_callback(app._connectors.close)
            try:
                await operator.start()
                await root_runs.start()
                app._state = AppState.ready
                async with create_task_group() as background:
                    app._background_tasks = background
                    app._dictation_lookups = background
                    app._thread_links.start(background)
                    background.start_soon(browsers.prepare_startup)
                    background.start_soon(run_official_model_updates)
                    memory_organizer.start(background)
                    if app._connectors is not None:
                        await app._connectors.start(background, resources=connector_resources)
                    if app._bot is not None:
                        background.start_soon(app._bot.run, automation_owned)
                    if app._voice is not None:
                        app._voice.start(background)
                    app._logins = LoginSessions(
                        background, app._account, app.subscription_accounts, app.subscription_usage
                    )
                    background.start_soon(app.subscription_usage.poll)
                    background.start_soon(app._prune_storage_periodically)
                    background.start_soon(app._maintain_read_models)
                    background.start_soon(app._migrate_display_sidecars)
                    background.start_soon(root_runs.maintain_acp_sessions)
                    if host_mode == "webui":
                        background.start_soon(environment_monitoring.run)
                    await recover_restart(restart_coordinator, root_runs, operator)
                    if app._schedules is not None:
                        background.start_soon(app._schedules.run)
                    await tool_executions.recover()
                    await tool_executions.restore()
                    background.start_soon(tool_executions.maintain)
                    if web_push is not None:
                        background.start_soon(web_push.run)
                    if configuration_path is not None:
                        background.start_soon(app._observe_configuration)
                    graceful = False
                    try:
                        yield app
                        graceful = True
                    finally:
                        with CancelScope(shield=True):
                            await app._stop(graceful=graceful)
                        background.cancel_scope.cancel()
            finally:
                try:
                    await app._close_collaborators()
                finally:
                    if app._connectors is not None:
                        with CancelScope(shield=True):
                            await app._connectors.close()
                with CancelScope(shield=True):
                    app.shutdown.enter("committing restart handoff")
                    await restart_coordinator.commit()
                    app.shutdown.enter("closing shared resources and storage")
                app._state = AppState.closed
    finally:
        if app is not None:
            app._state = AppState.closed
        elif operator is not None:
            await operator.close(timeout_seconds=settings.shutdown_timeout_seconds)


__all__ = [
    "AppState",
    "AppStatus",
    "HarnessUiApp",
    "HarnessUiIntegrations",
    "ThreadWatch",
    "open_harness_ui_app",
]
