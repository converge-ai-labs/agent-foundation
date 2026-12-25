"""The Harness agent a run executes: its configuration resolved, its models opened, its definition built.

`resolve` reads what the definition depends on in the caller's short session, `open_models` opens the
models outside any session, and `build` composes the definition without I/O. A definition is built per
attempt, so its capabilities hold state for one Harness run only.

The definition selects every model by its model key, which `model_resolver` resolves to the opened model, so
each model call names the model it calls: the call check admits it, and its usage is attributed and priced, as
that model, whatever upstream model name it shares with another.

Everything bound to the attempt stays the worker's: boundaries, connections, environments, web backends,
skill content, asset publishing, the async subagent operator and the run bindings. `build` asks the
worker for them once per agent of the inline graph.
"""

from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from a13n_harness import (
    AgentContext,
    AgentDefinition,
    AgentSpec,
    DelegationContextPolicy,
    ExecutableAgent,
    HarnessBuilder,
    HarnessInstrumentation,
    HarnessModelCharacteristics,
    HarnessState,
    ModelRecoveryPolicy,
    RequestContext,
    RunBindings,
    RunConfiguration,
    RunModelResolver,
    SubagentDefinition,
)
from a13n_harness.capabilities import (
    AsyncUserInteractionCapability,
    CompactionCapability,
    FileContextCapability,
    HandoffCapability,
    SubagentCapability,
    SubagentOperator,
    UserInteractionCapability,
)
from a13n_harness.capabilities.web import WebCapability
from a13n_harness.compaction import CompactionOperator, CompactionResult, CompactionTarget
from a13n_harness.environment import DynamicEnvironmentCapability
from a13n_harness.live import HarnessLiveStream, LiveWebRTC
from a13n_harness.metering import ModelUsageBinding
from a13n_harness.model_affinity import derive_model_affinity_id
from a13n_harness.models.inference import RequestHeadersModel
from a13n_harness.plugin_factories import HarnessPluginFactoryCatalog, HarnessPluginFactoryContext
from a13n_harness.pricing import PricingCatalog
from a13n_harness.tools.client import ClientToolsCapability, ClientToolsSpec
from a13n_harness.tools.permissions import ToolPermissionsCapability
from a13n_harness.toolsets.file_media import (
    AgentMediaUnderstandingProvider,
    MediaUnderstandingError,
    MediaUnderstandingRequest,
    MediaUnderstandingResult,
    NativeInputMediaKind,
)
from pydantic import JsonValue
from pydantic_ai.agent.abstract import AgentRetries
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.models import Model, ModelResolutionContext
from pydantic_ai.realtime import RealtimeModelSettings
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import UsageLimits
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppActivation, AppCatalog
from a13n_service.providers.model_settings import DEFAULT_AUTO_PROMPT_CACHE, AutoPromptCachePolicy, effective_settings
from a13n_service.providers.realtime import PROTOCOLS
from a13n_service.providers.registry import Registry
from a13n_service.resources.agents import definition, stored, toolsets
from a13n_service.resources.agents.schemas import AgentConfig, AgentOverride, SubagentSelection
from a13n_service.resources.agents.validation import connection_info, require_subagent_tool_names, subagent_graph
from a13n_service.resources.models.media import resolve_readers, workspace_media
from a13n_service.resources.models.realtime import open_realtime_model
from a13n_service.resources.models.runtime import open_model
from a13n_service.resources.models.service import (
    ResolvedModel,
    model_settings,
    require_request_model,
    resolve_model,
)
from a13n_service.runs.definitions import Definition
from a13n_service.runs.pricing import ModelPricingCapability
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tool_discovery import native_discovery
from a13n_service.settings import Worker
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, WorkspaceScope

if TYPE_CHECKING:
    from a13n_harness.live_desktop import LiveDesktopConfig


@dataclass(frozen=True, slots=True)
class ResolvedAgent:
    """One agent of the graph a run executes, with every live resource its definition reads."""

    agent_id: str
    definition_id: str
    revision_id: str | None
    # The execution configuration; at the root, with the run's override applied.
    config: AgentConfig
    model: ResolvedModel
    reviewer: ResolvedModel | None
    media: Mapping[NativeInputMediaKind, ResolvedModel]
    # Connection types determine permission identities; names describe their discovery groups.
    connections: Mapping[str, toolsets.ConnectionInfo]
    subagents: Mapping[str, "ResolvedSubagent"]
    auto_prompt_cache: AutoPromptCachePolicy = DEFAULT_AUTO_PROMPT_CACHE

    compaction_model: ResolvedModel | None = None

    def compaction_target(self) -> CompactionTarget | None:
        model = self.compaction_model
        if model is None:
            return None
        return CompactionTarget(
            model.key, model.config.model_name, model.provider.type, _settings(model, {}, self.auto_prompt_cache)
        )

    def agents(self) -> Iterator["ResolvedAgent"]:
        """This agent and every agent of its inline graph, possibly repeated."""
        yield self
        for subagent in self.subagents.values():
            if subagent.agent is not None:
                yield from subagent.agent.agents()

    def models(self) -> Iterator[ResolvedModel]:
        """Every model this agent and its inline subagents call, possibly repeated."""
        for agent in self.agents():
            yield agent.model
            if agent.reviewer is not None:
                yield agent.reviewer
            yield from agent.media.values()


@dataclass(frozen=True, slots=True)
class ResolvedSubagent:
    selection: SubagentSelection
    # The child revision the stored edge pins.
    revision_id: str
    # What the parent's model is told about the child.
    description: str
    # The child resolved to run inside the parent's run; None when it runs as a child run of its own.
    agent: ResolvedAgent | None


async def resolve(
    session: AsyncSession,
    principal: Principal,
    scope: WorkspaceScope,
    revision: Definition,
    *,
    authority: ExecutionAuthority,
    override: AgentOverride | None,
    registry: Registry,
    catalog: PricingCatalog | None = None,
    activation: AppActivation | None = None,
) -> ResolvedAgent:
    """The revision with the run's override applied, and every model and inline subagent it reaches.

    Models must still be usable by the run's principal under its authority; subagent revisions are pinned.
    """
    config = stored.require_effective(revision.config, override, revision_id=revision.definition_id)
    graph = await subagent_graph(session, scope.workspace_id, revision.agent_id, config)
    models: dict[str, ResolvedModel] = {}

    async def model(key: str) -> ResolvedModel:
        if key not in models:
            models[key] = await resolve_model(
                session,
                principal,
                scope,
                key,
                authority=authority,
                catalog=catalog,
                registry=registry,
                activation=activation,
            )
        return models[key]

    defaults = await workspace_media(session, scope.workspace_id)

    async def node(agent_id: str, definition_id: str, revision_id: str | None, config: AgentConfig) -> ResolvedAgent:
        subagents = {}
        for name, edge in config.subagents.named.items():
            assert edge.revision_id is not None, "stored edges are pinned"
            child = graph[edge.revision_id]
            subagents[name] = ResolvedSubagent(
                selection=edge,
                revision_id=child.revision_id,
                description=edge.description or child.description,
                agent=await node(child.agent_id, child.revision_id, child.revision_id, child.config)
                if config.subagents.mode == "inline"
                else None,
            )
        primary = await model(config.model)
        model_settings(
            primary.config, primary.provider, config.model_settings, registry=registry, field="model_settings"
        )
        target = None if config.compaction_model is None else await model(config.compaction_model)
        if target is not None:
            require_request_model(target, field="compaction_model")
            model_settings(target.config, target.provider, {}, registry=registry, field="compaction_model")
        reviewer = None if config.reviewer is None else await model(config.reviewer.model)
        if reviewer is not None and config.reviewer is not None:
            require_request_model(reviewer, field="reviewer.model")
            model_settings(
                reviewer.config,
                reviewer.provider,
                config.reviewer.model_settings or {},
                registry=registry,
                field="reviewer.model_settings",
            )
        connections = await connection_info(
            session, scope.workspace_id, [item.connection_id for item in config.connection_tools]
        )
        definition.validate_tool_search_connections(config, connections)
        return ResolvedAgent(
            agent_id=agent_id,
            definition_id=definition_id,
            revision_id=revision_id,
            config=config,
            model=primary,
            compaction_model=target,
            reviewer=reviewer,
            media=await resolve_readers(
                scope.workspace_id, config.media_understanding, defaults, model, registry=registry
            ),
            connections=connections,
            subagents=subagents,
            auto_prompt_cache=registry.auto_prompt_cache,
        )

    return await node(revision.agent_id, revision.definition_id, revision.revision_id, config)


async def open_models(
    stack: AsyncExitStack,
    runtime: Runtime,
    agent: ResolvedAgent,
    *,
    configuration: RunConfiguration,
    request_context: RequestContext | None = None,
) -> dict[str, Model]:
    """Open the Agent's Models once under the captured Run configuration."""
    policy = runtime.endpoint_policy.for_run(configuration)
    opened: dict[str, Model] = {}
    for model in agent.models():
        if model.key not in opened and model.config.model_api not in PROTOCOLS:
            opened[model.key] = await stack.enter_async_context(
                open_model(
                    model,
                    registry=runtime.registry,
                    storage=runtime.storage,
                    keys=runtime.keys,
                    policy=policy,
                    settings=runtime.settings.providers,
                    request_context=request_context,
                )
            )
    return opened


@asynccontextmanager
async def open_realtime(
    runtime: Runtime,
    agent: ResolvedAgent,
    executable: ExecutableAgent[Any],
    *,
    bindings: RunBindings,
    previous_state: HarnessState | None = None,
    compaction_result: CompactionResult | None = None,
    model_settings: RealtimeModelSettings | None = None,
    usage_limits: UsageLimits | None = None,
    webrtc: LiveWebRTC | None = None,
    desktop: "LiveDesktopConfig | None" = None,
) -> AsyncIterator[HarnessLiveStream]:
    """Open the Agent's primary model for a caller that owns admission and continuation."""
    async with open_realtime_model(
        agent.model,
        registry=runtime.registry,
        keys=runtime.keys,
        policy=runtime.endpoint_policy.for_run(bindings.configuration),
        settings=runtime.settings.providers,
        model_settings=model_settings,
    ) as model:
        live = partial(
            executable.live,
            model=model,
            model_settings=model_settings,
            bindings=bindings,
            previous_state=previous_state,
            compaction_result=compaction_result,
            usage_limits=usage_limits,
            memory_context_bytes=runtime.settings.memory.context_bytes,
            # The Service transcript retains asset IDs; no need to accumulate raw image bytes here.
            retain_images_max=0,
            webrtc=webrtc,
        )
        yield live(desktop=desktop) if desktop is not None else live()


def model_resolver(agent: ResolvedAgent, models: Mapping[str, Model]) -> RunModelResolver:
    """The run's resolution of the model keys the definition selects, to the models `open_models` opened."""

    selected = {model.key: model for model in agent.models()}

    async def resolve(context: ModelResolutionContext[AgentContext], model_id: str) -> Model:
        return _thread_model(selected[model_id], models[model_id], context.deps.thread_id)

    return resolve


type HostCapabilities = Callable[[ResolvedAgent], Sequence[AbstractCapability[AgentContext]]]
type ToolSources = Callable[[ResolvedAgent], Mapping[str, AbstractCapability[AgentContext]]]
type ChildBindings = Callable[[ResolvedAgent, RunBindings], RunBindings]
type Operators = Callable[[ResolvedAgent], SubagentOperator]

_DEFAULT_WORKER = Worker()


def build(
    agent: ResolvedAgent,
    *,
    capabilities: HostCapabilities,
    tool_sources: ToolSources | None = None,
    child_bindings: ChildBindings | None = None,
    operators: Operators | None = None,
    plugins: HarnessPluginFactoryCatalog,
    instrumentation: HarnessInstrumentation | None,
    worker: Worker = _DEFAULT_WORKER,
    pricing_catalog: PricingCatalog | None = None,
    compaction: CompactionOperator | None = None,
    subagent_controls: bool = False,
    app_activation: AppActivation | None = None,
    apps: AppCatalog | None = None,
) -> ExecutableAgent[Any]:
    """The executable agent over the worker's attempt-bound parts; its run resolves models by `model_resolver`.

    `capabilities` returns the worker's capabilities for one agent of the inline graph, the root included.
    `child_bindings` derives an inline child's run bindings from those the Harness gives it, for what the
    child binds of its own, such as web backends and media understanding. `operators` returns the operator
    through which one async agent of the graph starts child runs over its own edges.
    """
    root = _Host(
        capabilities,
        child_bindings,
        operators,
        plugins,
        app_activation or AppActivation(),
        apps or AppCatalog(),
        ModelRecoveryPolicy(
            enabled=True,
            max_attempts=worker.model_recovery_max_attempts,
            backoff_initial_seconds=worker.model_recovery_backoff_initial_seconds,
            backoff_max_seconds=worker.model_recovery_backoff_max_seconds,
        ),
        tool_sources,
    ).compose(agent, compaction=compaction, controls=subagent_controls)
    # Each call is priced by its selected model's own pricing; inline subagents inherit the root's policy.
    prices = ModelPricingCapability(
        agent.models(), default_model_key=agent.model.key if agent.model.config.model_api in PROTOCOLS else None
    )
    return HarnessBuilder(instrumentation=instrumentation).build(
        root.with_updates(capabilities=(*root.capabilities, prices)), pricing_catalog=pricing_catalog
    )


def _thread_model(selected: ResolvedModel, native: Model, thread_id: str) -> Model:
    """Bind a detached view, never mutate a client shared by root and child calls."""
    header = selected.provider.config.get("session_affinity_header")
    if isinstance(header, str):
        return RequestHeadersModel(native, common_headers={header: derive_model_affinity_id(thread_id)})
    return native


@dataclass(frozen=True, slots=True)
class _MediaUnderstanding:
    agent: ResolvedAgent
    models: Mapping[str, Model]

    def supports(self, kind: NativeInputMediaKind) -> bool:
        return kind in self.agent.media

    async def understand(
        self, request: MediaUnderstandingRequest, *, usage: ModelUsageBinding | None = None
    ) -> MediaUnderstandingResult:
        # Media calls bypass the primary resolver. Their existing usage binding names the calling Thread.
        if usage is None or usage.owner is None:
            raise MediaUnderstandingError("media_understanding_context_missing")
        kind = request.kind
        model = self.agent.media.get(kind)
        if model is None:
            raise MediaUnderstandingError("media_understanding_unavailable")
        provider = AgentMediaUnderstandingProvider(
            models={kind: _thread_model(model, self.models[model.key], usage.owner.thread_id)},
            model_settings={kind: _settings(model, {}, self.agent.auto_prompt_cache)},
            model_ids={kind: model.key},
            image_input=model.config.characteristics.image_input,
        )
        return await provider.understand(request, usage=usage)


def media_understanding(agent: ResolvedAgent, models: Mapping[str, Model]) -> _MediaUnderstanding:
    """The agent's media binding, with affinity derived only when its calling Thread is known."""
    return _MediaUnderstanding(agent, models)


@dataclass(frozen=True, slots=True)
class _Host:
    capabilities: HostCapabilities
    child_bindings: ChildBindings | None
    operators: Operators | None
    plugins: HarnessPluginFactoryCatalog
    app_activation: AppActivation
    apps: AppCatalog
    model_recovery: ModelRecoveryPolicy
    tool_sources: ToolSources | None = None

    def compose(
        self, agent: ResolvedAgent, *, compaction: CompactionOperator | None = None, controls: bool = False
    ) -> AgentDefinition[Any]:
        config = agent.config
        require_subagent_tool_names(config, controls=controls and agent.revision_id is not None)
        sources = dict(self.tool_sources(agent) if self.tool_sources else {})
        environment = DynamicEnvironmentCapability(toolsets.environment_configuration(config.toolsets))
        sources["environment"] = environment
        permissions = self._permissions(agent)
        features: list[AbstractCapability[AgentContext]] = [
            *self.capabilities(agent),
            environment,
            FileContextCapability(),
            permissions,
            # Compacts at the agent's threshold of the model's context window.
            CompactionCapability(
                background=config.background_compaction if compaction is not None else False,
                operator=compaction,
            ),
        ]
        if config.toolsets["object_store"].enabled:
            from a13n_harness.capabilities.object_store import ObjectStoreCapability, ObjectStoreConfiguration

            sources["object_store"] = ObjectStoreCapability(
                ObjectStoreConfiguration.model_validate(config.toolsets["object_store"].config)
            )
            features.append(sources["object_store"])
        if (web := toolsets.web_tools(config.toolsets)) is not None:
            sources["web"] = WebCapability(toolsets.web_configuration(web))
            features.append(sources["web"])
        if (discovery := native_discovery(config, agent.connections)) is not None:
            features.append(discovery)
        if config.summarize:
            features.append(HandoffCapability())
        if config.user_questions:
            features.append(UserInteractionCapability())
        if config.async_user_questions:
            features.append(AsyncUserInteractionCapability())
        if (client := definition.client_toolset(config)) is not None:
            features.append(ClientToolsCapability(spec=ClientToolsSpec(default_toolsets=(client,))))
        if agent.revision_id is not None and (
            config.subagents.named
            or config.subagents.dynamic.enabled
            or (controls and config.subagents.mode == "async" and self.operators is not None)
        ):
            features.append(
                SubagentCapability()
                if config.subagents.mode == "inline"
                else SubagentCapability(
                    async_enabled=True, operator=self.operators(agent) if self.operators is not None else None
                )
            )
        return AgentDefinition(
            agent=AgentSpec(
                model=agent.model.key,
                instructions=config.instructions or None,
                model_settings=cast(
                    dict[str, Any], _settings(agent.model, config.model_settings, agent.auto_prompt_cache)
                )
                or None,
                retries=None if config.retries is None else AgentRetries(**config.retries.model_dump()),
                model_characteristics=_characteristics(agent),
                file_understanding=config.file_understanding,
                reference_duplicate_images=config.reference_duplicate_images,
            ),
            output_type=definition.agent_output_type(
                config, self.plugins, enabled=lambda key: self.app_activation.factory_enabled(key, self.apps)
            ),
            # The revision identifies the definition, so a child run can be matched to the edge that spawned it.
            definition_id=agent.definition_id,
            capabilities=tuple(features),
            tool_search=definition.tool_search(config, sources, agent.connections),
            plugins=tuple(
                self.plugins.plugin_source(
                    HarnessPluginFactoryContext(
                        plugin_key=selected.plugin_key,
                        plugin_id=selected.instance_name,
                        configuration=selected.config,
                        extensions={},
                    ),
                    enabled=self.app_activation.factory_enabled(selected.plugin_key, self.apps),
                )
                for selected in config.plugins
            ),
            subagents=tuple(self._subagent(name, subagent) for name, subagent in agent.subagents.items()),
            model_recovery=self.model_recovery,
        )

    def _permissions(self, agent: ResolvedAgent) -> ToolPermissionsCapability:
        permissions = definition.tool_permissions(
            agent.config, {id: item.type for id, item in agent.connections.items()}
        )
        reviewer = agent.config.reviewer
        if reviewer is None or agent.reviewer is None:
            return ToolPermissionsCapability(permissions)
        review = reviewer.model_copy(
            update={"model_settings": _settings(agent.reviewer, reviewer.model_settings or {}, agent.auto_prompt_cache)}
        )
        # The run's model resolver resolves `review.model`, the reviewer's model key.
        return ToolPermissionsCapability(permissions, review=review)

    def _subagent(self, name: str, subagent: ResolvedSubagent) -> SubagentDefinition:
        edge, child = subagent.selection, subagent.agent
        return SubagentDefinition(
            name=name,
            description=subagent.description,
            # A child run of its own builds its own definition; its parent needs only the child's identity.
            agent=self.compose(child)
            if child is not None
            else AgentDefinition(agent=AgentSpec(), output_type=str, definition_id=subagent.revision_id),
            context=DelegationContextPolicy(**edge.context.model_dump()),
            usage_limits=edge.usage_limits,
            run_bindings_factory=partial(self.child_bindings, child)
            if child is not None and self.child_bindings is not None
            else None,
        )


def _settings(
    model: ResolvedModel,
    settings: Mapping[str, JsonValue],
    auto_prompt_cache: AutoPromptCachePolicy = DEFAULT_AUTO_PROMPT_CACHE,
) -> ModelSettings:
    """The agent's native settings layered over the model's own defaults."""
    effective = effective_settings(
        model.config.model_api,
        model.config.defaults(),
        settings,
        auto_prompt_cache=auto_prompt_cache,
        model_name=model.config.model_name,
    )
    if isinstance(headers := effective.get("extra_headers"), dict):
        effective["extra_headers"] = {name.lower(): value for name, value in headers.items()}
    return cast(ModelSettings, effective)


def _characteristics(agent: ResolvedAgent) -> HarnessModelCharacteristics:
    """What the model declares, under the agent's context policy."""
    declared, policy = agent.model.config.characteristics, agent.config.model_characteristics
    return HarnessModelCharacteristics(
        capabilities=declared.capabilities,
        image_input=declared.image_input,
        media_profile=declared.media_profile,
        video_input=declared.video_input,
        audio_input=declared.audio_input,
        context_window_tokens=policy.context_window_tokens or declared.context_window_tokens,
        proactive_context_management_threshold=policy.proactive_context_management_threshold,
        compact_threshold=policy.compact_threshold,
    )
