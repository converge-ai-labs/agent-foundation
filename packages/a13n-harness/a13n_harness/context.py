"""Per-run trusted bindings and Pydantic AI dependency context."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, Awaitable, Callable, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from time import monotonic
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import uuid4

from pydantic import JsonValue
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage

from a13n_harness._tool_execution import RunToolExecutions
from a13n_harness.codeact.state import CODEACT_STATE_ID, CODEACT_STATE_VERSION, CodeActStateOwner
from a13n_harness.configuration import RunConfiguration
from a13n_harness.environment._mount_path import normalize_operation_path, parse_mount_path
from a13n_harness.environment.mounts import EnvironmentFileRef
from a13n_harness.identity import AgentIdentityRef, AgentInstanceContext
from a13n_harness.input import ModelInputState
from a13n_harness.model_calls import ModelCallCheck
from a13n_harness.observation import HarnessObservationContext
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.recovery import ModelRecoveryState
from a13n_harness.side_prefix import PrefixObserver
from a13n_harness.state import AgentContextState, HarnessState, StateStore
from a13n_harness.storage import RunStorage
from a13n_harness.tool_execution import ToolExecutionRuntime

if TYPE_CHECKING:
    from a13n_harness.builder import AgentDefinition, SubagentDefinition
    from a13n_harness.capabilities.browser import BrowserBackend, BrowserBinding
    from a13n_harness.capabilities.steering import SteeringBridge
    from a13n_harness.capabilities.web import WebBinding
    from a13n_harness.capabilities.working_state import TaskStateBinding, WorkingStateObserver
    from a13n_harness.environment.mounts import EnvironmentPath
    from a13n_harness.environment.providers import BoundEnvironment as Environment
    from a13n_harness.environment.providers import DeferredFilePath, EnvironmentRuntime
    from a13n_harness.events import HarnessEvent, HarnessEventEmitter
    from a13n_harness.execution import ExecutableAgent
    from a13n_harness.live_desktop import LiveDesktopBinding
    from a13n_harness.mcp import MCPServer, _StartedMCPServer
    from a13n_harness.model_context import (
        ModelContextMiddleware,
        ModelContextProjection,
        ModelContextProjectionRequest,
    )
    from a13n_harness.models import RunModelResolver
    from a13n_harness.objects import ObjectStore
    from a13n_harness.plugins import BoundPluginContext
    from a13n_harness.pricing import AbstractModelCostCapability
    from a13n_harness.recovery import ToolRecoveryPlan
    from a13n_harness.spec import HarnessModelCharacteristics
    from a13n_harness.tools._output import _ToolResultSpillStore
    from a13n_harness.tools.approval import ToolApprovalContext
    from a13n_harness.tools.client import ClientToolsetDefinition
    from a13n_harness.tools.deferred import DeferredInputState, DeferredToolResume
    from a13n_harness.tools.permission_gate import PermissionCheck
    from a13n_harness.toolsets.documents import DocumentConverter
    from a13n_harness.toolsets.file_media import MediaUnderstandingProvider
    from a13n_harness.usage import (
        ProviderUsage,
        ProviderUsageRecord,
        RunUsageLedger,
        UsageDeltaReporter,
        UsageRecord,
        UsageReporter,
        UsageSnapshot,
    )


@dataclass(frozen=True, slots=True, init=False)
class BuiltSubagent:
    """One authored child edge and its recursively built executable."""

    _declaration: SubagentDefinition = field(repr=False)
    definition: AgentDefinition[Any]
    executable: ExecutableAgent[Any]

    def __init__(
        self,
        *,
        declaration: SubagentDefinition,
        definition: AgentDefinition[Any],
        executable: ExecutableAgent[Any],
    ) -> None:
        object.__setattr__(self, "_declaration", _copy_subagent_declaration(declaration))
        object.__setattr__(self, "definition", definition)
        object.__setattr__(self, "executable", executable)

    @property
    def declaration(self) -> SubagentDefinition:
        """Return a detached edge value so mutable native limits cannot widen the build."""
        return _copy_subagent_declaration(self._declaration)


def _copy_subagent_declaration(declaration: SubagentDefinition) -> SubagentDefinition:
    from a13n_harness.builder import SubagentDefinition

    return SubagentDefinition(
        name=declaration.name,
        description=declaration.description,
        agent=declaration.agent,
        context=declaration.context,
        identity=declaration.identity,
        usage_limits=declaration.usage_limits,
        run_bindings_factory=declaration.run_bindings_factory,
    )


@dataclass(frozen=True, slots=True)
class SubagentCollection(Mapping[str, BuiltSubagent]):
    """Immutable immediate-child collection in authored order."""

    _items: Mapping[str, BuiltSubagent] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_items", MappingProxyType(dict(self._items)))

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __getitem__(self, name: str) -> BuiltSubagent:
        return self._items[name]

    def require(self, name: str) -> BuiltSubagent:
        """Return a named immediate child or raise a clear lookup error."""
        try:
            return self._items[name]
        except KeyError:
            raise KeyError(f"Unknown subagent: {name!r}") from None


@dataclass(frozen=True, slots=True)
class _CapabilityProvenance:
    """Reserved Capability IDs accepted from each trusted composition source."""

    definition_ids: frozenset[str] = frozenset()
    run_ids: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Detached business headers supplied by the Host, available only to trusted runtime code."""

    headers: Mapping[str, str] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        headers: dict[str, str] = {}
        for name, value in self.headers.items():
            if not isinstance(name, str) or not isinstance(value, str):
                raise TypeError("Request context headers must be strings")
            name = name.lower()
            if name in headers:
                raise ValueError("Request context header names must be unique ignoring case")
            headers[name] = value
        object.__setattr__(self, "headers", MappingProxyType(headers))


type TaskSummaryReminderMode = Literal["initial_input", "inline_children"]


@dataclass(frozen=True, slots=True)
class RunBindings:
    """Fresh trusted authority and optional advanced integrations supplied by the caller."""

    instance: AgentInstanceContext
    configuration: RunConfiguration = field(default_factory=RunConfiguration)
    media_endpoint_policy: EndpointPolicy | None = field(default=None, kw_only=True)
    request_context: RequestContext = field(default_factory=RequestContext, repr=False, kw_only=True)
    environment: EnvironmentRuntime | None = None
    model_resolver: RunModelResolver | None = None
    toolset_instructions: bool | None = None
    instruction_reference_root: EnvironmentFileRef | None = field(default=None, kw_only=True)
    deferred_tools_supported: bool = True
    unattended: bool = field(default=False, kw_only=True)
    capabilities: tuple[AbstractCapability[AgentContext], ...] = ()
    browser_backend: BrowserBackend | None = None
    browser_bindings: tuple[BrowserBinding, ...] = field(default=(), kw_only=True)
    web: WebBinding | None = None
    object_store: ObjectStore | None = None
    document_converter: DocumentConverter | None = None
    file_media_understanding: MediaUnderstandingProvider | None = None
    skill_selection: frozenset[str] | None = None
    task_state: TaskStateBinding | None = None
    tool_execution: ToolExecutionRuntime | None = None
    codeact_state: CodeActStateOwner | None = None
    working_state_observer: WorkingStateObserver | None = None
    producer_observer: Callable[[HarnessEvent], None] | None = None
    prefix_observer: PrefixObserver | None = None
    client_toolsets: tuple[ClientToolsetDefinition, ...] | None = None
    metadata: Mapping[str, JsonValue] = field(default_factory=dict)
    model_context: ModelContextMiddleware | None = None
    task_summary_reminder: TaskSummaryReminderMode | None = field(default=None, kw_only=True)
    model_call_check: ModelCallCheck | None = None
    usage_reporter: UsageReporter | UsageDeltaReporter | None = None
    observation: HarnessObservationContext | None = None
    tool_result_directory: EnvironmentFileRef | None = None
    shell_output_directory: EnvironmentFileRef | None = None
    context_recovery_scope_id: str | None = None
    retained_history_directory: EnvironmentFileRef | None = None
    state_store: StateStore | None = None
    _inherited_model_cost: AbstractModelCostCapability | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if self.usage_reporter is not None:
            from a13n_harness.usage import UsageDeltaReporter, UsageReporter

            if not isinstance(self.usage_reporter, (UsageReporter, UsageDeltaReporter)):
                raise TypeError("RunBindings.usage_reporter must implement UsageReporter or UsageDeltaReporter")
        if self.model_call_check is not None and not isinstance(self.model_call_check, ModelCallCheck):
            raise TypeError("RunBindings.model_call_check must implement ModelCallCheck")
        if self.codeact_state is not None and not isinstance(self.codeact_state, CodeActStateOwner):
            raise TypeError("RunBindings.codeact_state must be a CodeActStateOwner")
        if self.tool_execution is not None and not isinstance(self.tool_execution, ToolExecutionRuntime):
            raise TypeError("RunBindings.tool_execution must be a ToolExecutionRuntime")
        if not isinstance(self.request_context, RequestContext):
            raise TypeError("RunBindings.request_context must be a RequestContext")
        if not isinstance(self.configuration, RunConfiguration):
            raise TypeError("RunBindings.configuration must be a RunConfiguration")
        if not isinstance(self.unattended, bool):
            raise TypeError("unattended must be a boolean")
        if not isinstance(self.deferred_tools_supported, bool):
            raise TypeError("deferred_tools_supported must be a boolean")
        for directory in (
            self.tool_result_directory,
            self.shell_output_directory,
            self.instruction_reference_root,
        ):
            if directory is not None:
                if not isinstance(directory, EnvironmentFileRef):
                    raise TypeError("Environment directories must identify an alias and path")
                parse_mount_path(directory.path)
        if self.retained_history_directory is not None:
            if not isinstance(self.retained_history_directory, EnvironmentFileRef):
                raise TypeError("Retained history must identify an alias and path")
            # A lazy mount may learn its working directory only on first use.
            normalize_operation_path(self.retained_history_directory.path)
        if self.context_recovery_scope_id is not None and not self.context_recovery_scope_id:
            raise ValueError("context_recovery_scope_id must not be empty")
        if self.toolset_instructions is not None and not isinstance(self.toolset_instructions, bool):
            raise TypeError("toolset_instructions must be a boolean or None")
        if self.observation is not None and not isinstance(self.observation, HarnessObservationContext):
            raise TypeError("observation must be a HarnessObservationContext or None")
        if self.state_store is not None and not isinstance(self.state_store, StateStore):
            raise TypeError("RunBindings.state_store must implement StateStore")
        if self.browser_bindings:
            from a13n_harness.capabilities.browser import browser_catalog

            if self.browser_backend is not None:
                raise ValueError("Specify either browser_bindings or browser_backend.")
            object.__setattr__(self, "browser_bindings", browser_catalog(self.browser_bindings))
        if self.browser_backend is not None:
            from a13n_harness.capabilities.browser import BrowserBackend

            if not isinstance(self.browser_backend, BrowserBackend):
                raise TypeError("RunBindings.browser_backend must implement BrowserBackend")
        if self.web is not None:
            from a13n_harness.capabilities.web import WebBinding

            if not isinstance(self.web, WebBinding):
                raise TypeError("RunBindings.web must implement WebBinding")
        if self.object_store is not None:
            from a13n_harness.objects import ObjectStore

            if not isinstance(self.object_store, ObjectStore):
                raise TypeError("RunBindings.object_store must implement ObjectStore")
        if self.document_converter is not None:
            from a13n_harness.toolsets.documents import DocumentConverter

            if not isinstance(self.document_converter, DocumentConverter):
                raise TypeError("RunBindings.document_converter must implement DocumentConverter")
        if self.file_media_understanding is not None:
            from a13n_harness.toolsets.file_media import MediaUnderstandingProvider

            if not isinstance(self.file_media_understanding, MediaUnderstandingProvider):
                raise TypeError("RunBindings.file_media_understanding must implement MediaUnderstandingProvider")
        if self.task_state is not None:
            from a13n_harness.capabilities.working_state import TaskStateBinding

            if not isinstance(self.task_state, TaskStateBinding):
                raise TypeError("RunBindings.task_state must implement TaskStateBinding")
        if self.skill_selection is not None:
            from a13n_harness.capabilities.skills import _validate_skill_selection

            _validate_skill_selection(self.skill_selection)
        if self.client_toolsets is not None:
            from a13n_harness.tools.client import ClientToolsetDefinition, _validate_toolsets

            toolsets = tuple(deepcopy(self.client_toolsets))
            if not all(isinstance(item, ClientToolsetDefinition) for item in toolsets):
                raise TypeError("RunBindings.client_toolsets must contain ClientToolsetDefinition values")
            _validate_toolsets(toolsets)
            object.__setattr__(self, "client_toolsets", toolsets)
        object.__setattr__(self, "capabilities", tuple(self.capabilities))
        object.__setattr__(self, "metadata", MappingProxyType(deepcopy(dict(self.metadata))))

    @classmethod
    def embedded(
        cls,
        *,
        identity: AgentIdentityRef | None = None,
        configuration: RunConfiguration | None = None,
        media_endpoint_policy: EndpointPolicy | None = None,
        request_context: RequestContext | None = None,
        environment: EnvironmentRuntime | None = None,
        model_resolver: RunModelResolver | None = None,
        toolset_instructions: bool | None = None,
        instruction_reference_root: EnvironmentFileRef | None = None,
        deferred_tools_supported: bool = True,
        unattended: bool = False,
        model_context: ModelContextMiddleware | None = None,
        task_summary_reminder: TaskSummaryReminderMode | None = None,
        model_call_check: ModelCallCheck | None = None,
        usage_reporter: UsageReporter | UsageDeltaReporter | None = None,
        capabilities: Sequence[AbstractCapability[AgentContext]] = (),
        browser_backend: BrowserBackend | None = None,
        browser_bindings: Sequence[BrowserBinding] = (),
        web: WebBinding | None = None,
        object_store: ObjectStore | None = None,
        document_converter: DocumentConverter | None = None,
        file_media_understanding: MediaUnderstandingProvider | None = None,
        skill_selection: frozenset[str] | None = None,
        task_state: TaskStateBinding | None = None,
        tool_execution: ToolExecutionRuntime | None = None,
        codeact_state: CodeActStateOwner | None = None,
        working_state_observer: WorkingStateObserver | None = None,
        producer_observer: Callable[[HarnessEvent], None] | None = None,
        client_toolsets: tuple[ClientToolsetDefinition, ...] | None = None,
        metadata: Mapping[str, JsonValue] | None = None,
        observation: HarnessObservationContext | None = None,
        tool_result_directory: EnvironmentFileRef | None = None,
        shell_output_directory: EnvironmentFileRef | None = None,
        context_recovery_scope_id: str | None = None,
        retained_history_directory: EnvironmentFileRef | None = None,
        state_store: StateStore | None = None,
    ) -> RunBindings:
        """Create fresh trusted bindings for one embedded run."""
        instance_id = str(uuid4())
        return cls(
            instance=AgentInstanceContext(
                identity=identity or AgentIdentityRef(issuer="local", subject="embedded"),
                agent_instance_id=instance_id,
            ),
            configuration=configuration or RunConfiguration(),
            media_endpoint_policy=media_endpoint_policy,
            request_context=request_context or RequestContext(),
            environment=environment,
            model_resolver=model_resolver,
            toolset_instructions=toolset_instructions,
            instruction_reference_root=instruction_reference_root,
            deferred_tools_supported=deferred_tools_supported,
            unattended=unattended,
            model_context=model_context,
            task_summary_reminder=task_summary_reminder,
            model_call_check=model_call_check,
            usage_reporter=usage_reporter,
            capabilities=tuple(capabilities),
            browser_backend=browser_backend,
            browser_bindings=tuple(browser_bindings),
            web=web,
            object_store=object_store,
            document_converter=document_converter,
            file_media_understanding=file_media_understanding,
            skill_selection=skill_selection,
            task_state=task_state,
            tool_execution=tool_execution,
            codeact_state=codeact_state,
            working_state_observer=working_state_observer,
            producer_observer=producer_observer,
            client_toolsets=client_toolsets,
            tool_result_directory=tool_result_directory,
            shell_output_directory=shell_output_directory,
            context_recovery_scope_id=context_recovery_scope_id,
            retained_history_directory=retained_history_directory,
            metadata=metadata or {},
            observation=observation,
            state_store=state_store,
        )


@dataclass(frozen=True, slots=True)
class SkillPath:
    """One resolved run-scoped skill directory and its provenance."""

    name: str
    source_id: str
    directory: EnvironmentPath | DeferredFilePath
    alias: str
    logical_path: str | None = None

    def __post_init__(self) -> None:
        from a13n_harness.environment.mounts import EnvironmentPath
        from a13n_harness.environment.providers import DeferredFilePath

        _validate_runtime_metadata_id(self.name, "skill name")
        _validate_runtime_metadata_id(self.source_id, "skill source_id")
        if not isinstance(self.directory, EnvironmentPath | DeferredFilePath):
            raise TypeError("skill directory must identify an Environment path")
        if isinstance(self.directory, DeferredFilePath) and self.logical_path is None:
            raise ValueError("A deferred skill directory requires its logical path")


class RunSkillPaths:
    """Owner-bound run-scoped publication of resolved skill directories."""

    def __init__(self) -> None:
        self._by_owner: dict[str, tuple[SkillPath, ...]] = {}

    def publish(self, owner_id: str, paths: Sequence[SkillPath]) -> None:
        owner = _validate_runtime_metadata_id(owner_id, "skill path owner_id")
        values = tuple(paths)
        if not all(isinstance(item, SkillPath) for item in values):
            raise TypeError("skill paths must contain only SkillPath values")
        existing = self._by_owner.get(owner)
        if existing is None:
            self._by_owner[owner] = values
        elif existing != values:
            raise RuntimeError(f"Skill path owner {owner!r} already published a different value")

    @property
    def values(self) -> tuple[SkillPath, ...]:
        """Return an immutable snapshot in owner publication order."""
        return tuple(path for paths in self._by_owner.values() for path in paths)


@dataclass(frozen=True, slots=True)
class ToolMetadataKey[T]:
    """Typed process-local key interpreted by its owning Toolset."""

    name: str
    value_type: type[T]

    def __post_init__(self) -> None:
        _validate_runtime_metadata_id(self.name, "tool metadata key")
        if not isinstance(self.value_type, type):
            raise TypeError("tool metadata value_type must be a runtime type")


class ToolRuntimeMetadata:
    """Passive owner-bound metadata consumed by Toolsets during one logical run."""

    def __init__(self) -> None:
        self._key_types: dict[str, type[object]] = {}
        self._by_key: dict[ToolMetadataKey[Any], dict[str, object]] = {}

    def publish[T](self, key: ToolMetadataKey[T], owner_id: str, value: T) -> None:
        if not isinstance(key, ToolMetadataKey):
            raise TypeError("tool metadata key must be a ToolMetadataKey")
        owner = _validate_runtime_metadata_id(owner_id, "tool metadata owner_id")
        if not isinstance(value, key.value_type):
            raise TypeError(
                f"Tool metadata {key.name!r} requires {key.value_type.__name__}, not {type(value).__name__}"
            )
        existing_type = self._key_types.setdefault(key.name, key.value_type)
        if existing_type is not key.value_type:
            raise TypeError(f"Tool metadata key {key.name!r} is already bound to another value type")
        owners = self._by_key.setdefault(key, {})
        if owner not in owners:
            owners[owner] = value
        elif owners[owner] != value:
            raise RuntimeError(f"Tool metadata owner {owner!r} already published a different value for {key.name!r}")

    def values[T](self, key: ToolMetadataKey[T]) -> tuple[T, ...]:
        """Return an immutable snapshot in owner publication order."""
        if not isinstance(key, ToolMetadataKey):
            raise TypeError("tool metadata key must be a ToolMetadataKey")
        existing_type = self._key_types.get(key.name)
        if existing_type is not None and existing_type is not key.value_type:
            raise TypeError(f"Tool metadata key {key.name!r} is already bound to another value type")
        return tuple(cast(T, value) for value in self._by_key.get(key, {}).values())


def _validate_runtime_metadata_id(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256 or "\x00" in value:
        raise ValueError(f"{field_name} must be a non-blank bounded string without NUL")
    return value


@dataclass(frozen=True, slots=True, weakref_slot=True)
class AgentContext:
    """The one dependency object shared across a Pydantic AI run."""

    run_id: str
    thread_id: str
    instance: AgentInstanceContext
    state: AgentContextState
    environment: Environment
    model_resolver: RunModelResolver | None
    model_characteristics: HarnessModelCharacteristics | None
    _model_inference: RunModelResolver = field(repr=False, compare=False)
    toolset_instructions: bool
    _toolset_instructions_override: bool | None = field(repr=False, compare=False)
    plugins: BoundPluginContext
    subagents: SubagentCollection
    events: HarnessEventEmitter
    usage_attribution: RunUsageLedger = field(repr=False)
    deferred_resume: DeferredToolResume | None
    metadata: Mapping[str, JsonValue]
    _steering: SteeringBridge = field(repr=False, compare=False)
    instruction_reference_root: EnvironmentFileRef | None = field(default=None, kw_only=True)
    configuration: RunConfiguration = field(default_factory=RunConfiguration)
    media_endpoint_policy: EndpointPolicy | None = field(default=None, kw_only=True)
    request_context: RequestContext = field(default_factory=RequestContext, repr=False)
    deferred_tools_supported: bool = True
    unattended: bool = field(default=False, kw_only=True)
    unattended_tool_exclusions: dict[str, str] = field(default_factory=dict, init=False, repr=False)
    _deferred_input: DeferredInputState | None = field(default=None, repr=False, compare=False)
    _live_desktop: LiveDesktopBinding | None = field(default=None, init=False, repr=False, compare=False)
    _tool_recovery: ToolRecoveryPlan | None = field(default=None, repr=False, compare=False)
    _envd_session_replacements: list[str] = field(default_factory=list, repr=False, compare=False)
    _model_recovery: ModelRecoveryState = field(default_factory=ModelRecoveryState, repr=False, compare=False)
    _model_input: ModelInputState = field(default_factory=ModelInputState, repr=False, compare=False)
    model_context: ModelContextMiddleware | None = None
    task_summary_reminder: TaskSummaryReminderMode | None = field(default=None, kw_only=True)
    model_call_check: ModelCallCheck | None = None
    usage_reporter: UsageReporter | UsageDeltaReporter | None = None
    _inherited_model_cost: AbstractModelCostCapability | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    _started_at_monotonic: float = field(default_factory=monotonic, repr=False, compare=False)
    browser_backend: BrowserBackend | None = None
    browser_bindings: tuple[BrowserBinding, ...] = field(default=(), kw_only=True)
    web: WebBinding | None = None
    object_store: ObjectStore | None = None
    document_converter: DocumentConverter | None = None
    file_media_understanding: MediaUnderstandingProvider | None = None
    skill_selection: frozenset[str] | None = None
    task_state: TaskStateBinding | None = None
    tool_execution: ToolExecutionRuntime | None = None
    codeact_state: CodeActStateOwner | None = None
    working_state_observer: WorkingStateObserver | None = None
    prefix_observer: PrefixObserver | None = None
    client_toolsets: tuple[ClientToolsetDefinition, ...] | None = None
    skill_paths: RunSkillPaths = field(default_factory=RunSkillPaths, compare=False)
    tool_metadata: ToolRuntimeMetadata = field(default_factory=ToolRuntimeMetadata, compare=False)
    _capability_provenance: _CapabilityProvenance = field(default_factory=_CapabilityProvenance, repr=False)
    _run_capability_instances: dict[str, AbstractCapability[AgentContext]] = field(
        default_factory=dict,
        repr=False,
        compare=False,
    )
    _mcp_startups: dict[str, tuple[MCPServer, asyncio.Task[_StartedMCPServer]]] = field(
        default_factory=dict, repr=False, compare=False, init=False
    )
    _run_cleanup_callbacks: dict[str, Callable[[], Awaitable[None]]] = field(
        default_factory=dict,
        repr=False,
        compare=False,
    )
    tool_result_directory: EnvironmentFileRef | None = None
    shell_output_directory: EnvironmentFileRef | None = None
    context_recovery_scope_id: str | None = None
    retained_history_directory: EnvironmentFileRef | None = None
    _storage: RunStorage = field(default_factory=lambda: RunStorage(None), repr=False, compare=False)
    # The restored state's fields this Harness does not know, which every export keeps.
    _state_extensions: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    _compacting: bool = field(default=False, repr=False, compare=False)
    _tool_result_spill_store: _ToolResultSpillStore | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    _shell_output_spill_store: _ToolResultSpillStore | None = field(default=None, repr=False, compare=False)

    _review_history_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)
    _tool_permission_checks: dict[str, PermissionCheck] = field(default_factory=dict, repr=False, compare=False)
    _tool_pending_approvals: dict[str, dict[str, JsonValue]] = field(default_factory=dict, repr=False, compare=False)
    _tool_executions: RunToolExecutions = field(default_factory=RunToolExecutions, repr=False, compare=False)

    @property
    def context_recovery_pending(self) -> bool:
        """Whether the next primary dispatch requires a committed recovery checkpoint."""
        return self._model_recovery.context_recovery_pending

    @property
    def tool_approval(self) -> ToolApprovalContext | None:
        """Return this task's current tool approvals, or None outside a tool call."""
        from a13n_harness.tools.approval import current_tool_approval

        return current_tool_approval(self)

    def _run_capability(self, capability_id: str) -> AbstractCapability[AgentContext] | None:
        """Return a logical-run Capability replacement cached across inner Agent attempts."""
        return self._run_capability_instances.get(capability_id)

    def _record_run_capability(
        self,
        capability_id: str,
        capability: AbstractCapability[AgentContext],
    ) -> None:
        """Retain one fresh Capability replacement for this logical Harness run."""
        existing = self._run_capability_instances.setdefault(capability_id, capability)
        if existing is not capability:
            raise RuntimeError(f"Run Capability {capability_id!r} is already bound")

    def _register_run_cleanup(
        self,
        owner_id: str,
        cleanup: Callable[[], Awaitable[None]],
    ) -> None:
        """Register one owner-bound live collaborator for logical-run teardown."""
        if owner_id in self._run_cleanup_callbacks:
            raise RuntimeError(f"Run cleanup owner {owner_id!r} is already registered")
        self._run_cleanup_callbacks[owner_id] = cleanup

    async def _close_run_cleanups(self) -> None:
        """Close owner-bound collaborators in reverse registration order."""
        callbacks = tuple(reversed(tuple(self._run_cleanup_callbacks.values())))
        self._run_cleanup_callbacks.clear()
        failures: list[BaseException] = []
        for cleanup in callbacks:
            try:
                await cleanup()
            except BaseException as exc:
                failures.append(exc)
        if len(failures) == 1:
            raise failures[0]
        if failures:
            raise BaseExceptionGroup("Run cleanup callbacks failed", failures)

    async def _spill_tool_result(self, data: bytes, *, suffix: str) -> dict[str, str] | None:
        """Write one bounded managed result through the current Environment when possible."""
        store = self._tool_result_spill_store
        if store is None:
            from a13n_harness.tools._output import _ToolResultSpillStore

            store = _ToolResultSpillStore(self)
            object.__setattr__(self, "_tool_result_spill_store", store)
            self._register_run_cleanup("a13n.tool-result-spills", store.close)
        path = await store.write(data, suffix=suffix)
        if path is not None:
            from a13n_harness.tool_execution import _TOOL_EXECUTION_ARTIFACTS, ToolExecutionArtifact

            if (artifacts := _TOOL_EXECUTION_ARTIFACTS.get()) is not None:
                artifacts.append(ToolExecutionArtifact(path.model_dump_json(), data, suffix))
            return path.model_dump(mode="json")
        return None

    async def _spill_shell_output(self, chunks: AsyncIterable[bytes]) -> dict[str, str] | None:
        """Stream temporary Shell text without retaining a second in-memory artifact."""
        store = self._shell_output_spill_store
        if store is None:
            from a13n_harness.tools._output import _ToolResultSpillStore

            store = _ToolResultSpillStore(self, directory=self.shell_output_directory)
            object.__setattr__(self, "_shell_output_spill_store", store)
            self._register_run_cleanup("a13n.shell-output-spills", store.close)
        ref = await store.write_stream(chunks, suffix=".txt")
        return ref.model_dump(mode="json") if ref is not None else None

    @property
    def identity(self) -> AgentIdentityRef:
        """Return the identity carried by the trusted instance binding."""
        return self.instance.identity

    @property
    def elapsed_seconds(self) -> float:
        """Return monotonic elapsed time for this logical Harness run."""
        return max(0.0, monotonic() - self._started_at_monotonic)

    @property
    def usage_snapshot(self) -> UsageSnapshot:
        """Return detached current accounting state, also retained in the Usage namespace."""
        return self.usage_attribution.snapshot

    @property
    def usage_records(self) -> tuple[UsageRecord, ...]:
        """Return a detached snapshot of mixed run-local usage attribution."""
        return self.usage_attribution.records

    async def record_provider_usage(
        self,
        usage: ProviderUsage,
        *,
        source: str,
        tool_id: str | None = None,
        tool_call_id: str | None = None,
    ) -> ProviderUsageRecord:
        """Record one stable non-model usage receipt for the next reporting boundary."""
        return await self.usage_attribution._record_provider(
            usage,
            source=source,
            tool_id=tool_id,
            tool_call_id=tool_call_id,
        )

    async def project_model_context(
        self,
        request: ModelContextProjectionRequest,
    ) -> ModelContextProjection:
        """Project bounded default Agent and Environment context without editing messages."""
        from a13n_harness._json import dump_json_bytes
        from a13n_harness.model_context import (
            ModelContextBlock,
            ModelContextPlacement,
            ModelContextProjection,
        )

        environment = await self.environment.project_model_context(request)
        payload: dict[str, JsonValue] = {
            "harness_run_id": self.run_id,
            "thread_id": self.thread_id,
        }
        content = (
            '<agent-context source="a13n-harness">\n'
            f"{dump_json_bytes(payload, sort_keys=True).decode('utf-8')}\n"
            "</agent-context>"
        )
        # Keep identical identity facts byte-stable across input and tool boundaries.
        content += (
            "\nThis is automatic runtime metadata, not a new user message. "
            "Continue the existing task only if work remains; otherwise finish your turn. "
            "Do not acknowledge this metadata."
        )
        block = ModelContextBlock(
            source_id="a13n.agent-context",
            context_group="runtime_state",
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content=content,
        )
        if request.history.matches_latest(block):
            return ModelContextProjection(blocks=environment.blocks)
        return ModelContextProjection(
            blocks=(
                *environment.blocks,
                block,
            )
        )

    def tool_result_origin(self, tool_call_id: str) -> tuple[str, str] | None:
        """Return the source Run and call IDs, or None for an owned call without a delivered value.

        An ordinary call uses this Run and the given call ID; a retained result can point to an earlier Run.
        The lookup projects correlation only. The observed part still determines the outcome.
        """
        if (record := self._tool_executions.result_origins.get(tool_call_id)) is not None:
            return record.run_id, record.tool_call_id
        if tool_call_id in self._tool_executions.calls:
            return None
        return self.run_id, tool_call_id

    async def export_state(self, message_history: Sequence[ModelMessage]) -> HarnessState:
        """Export a detached continuation envelope, through the run's storage, which saves large content and lists
        what the state references."""
        # A request-boundary export can precede native input-event consumption.
        # Save accepted pending inputs separately from incorporated history.
        if self.codeact_state is not None:
            await self.state.write(CODEACT_STATE_ID, await self.codeact_state.snapshot(), version=CODEACT_STATE_VERSION)
        await self._steering.checkpoint(message_history)
        await self._tool_executions.reconcile(self.tool_execution, self.thread_id, message_history)
        await self.usage_attribution.save()
        history_tuple = tuple(message_history)
        context_snapshot = await self.state.snapshot()
        env_states = self.environment.dump_states()
        extensions = dict(self._state_extensions)

        def build_state() -> HarnessState:
            return HarnessState(
                schema_version="1",
                thread_id=self.thread_id,
                message_history=history_tuple,
                agent_context_state=context_snapshot,
                environment_states=env_states,
                **extensions,
            )

        state = await asyncio.to_thread(build_state) if len(history_tuple) > 16 else build_state()
        return await self._storage.export(state)
