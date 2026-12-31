"""Fresh native Harness construction from one resolved Harness UI Run composition."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from a13n_harness import (
    AbstractHarnessPlugin,
    AgentContext,
    AgentDefinition,
    AgentSpec,
    ExecutableAgent,
    HarnessBuilder,
    HarnessInstrumentation,
    ModelRecoveryPolicy,
    RunConfiguration,
    SubagentDefinition,
)
from a13n_harness.capabilities import (
    AsyncUserInteractionCapability,
    CompactionCapability,
    HandoffCapability,
    SubagentCapability,
    ToolExecutionCapability,
    ToolSearchPlan,
    ToolSearchSelection,
)
from a13n_harness.capabilities.codeact import CodeActCapability, CodeActConfig
from a13n_harness.capabilities.memory import FileMemoryCapability, FileMount, MemoryCursors
from a13n_harness.capabilities.tool_review import AgentToolReviewer, ToolReviewConfig
from a13n_harness.context import TaskSummaryReminderMode
from a13n_harness.environment.models import FILE_EXECUTION_ACTIONS
from a13n_harness.errors import HarnessError, PluginError
from a13n_harness.mcp import UnavailableMCPToolset
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextNext,
    ModelContextPlacement,
    ModelContextProjection,
    ModelContextProjectionRequest,
    ModelContextRequestKind,
)
from a13n_harness.plugin_factories import HarnessPluginFactoryCatalog, HarnessPluginFactoryContext
from a13n_harness.plugins import PluginSource
from a13n_harness.pricing import PricingCatalog
from a13n_harness.recovery import DEFAULT_RECOVERY_PROMPT
from a13n_harness.token_pricing import TokenPricingCapability
from a13n_harness.tools import HARNESS_TOOL_METADATA_KEY, ToolPermissionsCapability
from a13n_harness.tools.metadata import normalize_harness_tool_metadata
from a13n_harness.tools.permissions import ToolPermissions
from a13n_harness.toolsets.computer import ComputerToolset
from a13n_harness.toolsets.file_media import NativeInputMediaKind
from a13n_harness.toolsets.files import FileToolset
from a13n_harness.toolsets.interaction import (
    ASK_USER_QUESTION_ASYNC_TOOL_NAME,
    ASK_USER_QUESTION_TOOL_NAME,
    UserInteractionToolset,
)
from a13n_harness.toolsets.shell import ShellToolset
from pydantic_ai import ModelRetry, RunContext, ToolOutput
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
from pydantic_ai.messages import TextContent
from pydantic_ai.toolsets import AbstractToolset, CombinedToolset, DynamicToolset, ToolsetTool, WrapperToolset
from pydantic_ai.usage import UsageLimits

from a13n_harness_ui.compaction import BackgroundCompaction
from a13n_harness_ui.compaction_model import CompactionRun
from a13n_harness_ui.environment_paths import EnvironmentPathLayout
from a13n_harness_ui.environment_profiles import FULL_CONTROL_PROFILE
from a13n_harness_ui.errors import CompositionError
from a13n_harness_ui.extensions import HarnessUiExtensionCatalog
from a13n_harness_ui.guardian_credits import GuardianParentCapability, GuardianReviewCapability
from a13n_harness_ui.mcp_adapters import HarnessUiMCP
from a13n_harness_ui.mcp_apps.connections import Connections
from a13n_harness_ui.mcp_oauth.service import McpOAuth
from a13n_harness_ui.mcp_runtime.connections import Connections as HostConnections
from a13n_harness_ui.media_understanding import FileMediaUnderstanding
from a13n_harness_ui.memory import MemoryOrganizationRun, bind_memory
from a13n_harness_ui.model_accounts.api_keys import ApiKeyStore
from a13n_harness_ui.model_context import CurrentAgentContextCapability
from a13n_harness_ui.model_runtime import HarnessUiModelResolver, SubscriptionSource, model_recipe_id
from a13n_harness_ui.schedules.capability import ScheduleCapability
from a13n_harness_ui.session_mcp import disambiguate_session_mcp_prefixes

if TYPE_CHECKING:
    from a13n_harness_ui.acp_execution import AcpTurn
    from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator

from a13n_harness.capabilities.web import WebBinding, WebCapability
from a13n_harness.toolsets.web import WebConfiguration

from a13n_harness_ui.app_plugins import AppPluginCatalog
from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.configuration.models import (
    AgentCreationConfiguration,
    NewRunSummaryReminderConfiguration,
    WebProviderResource,
    default_ui_run_configuration,
)

from .app_attachments import reconstruct_app_attachments
from .auxiliary import capability_configuration
from .host_tool_search import HOST_TOOL_SOURCES, HostToolGroupContext, host_tool_names
from .mcp_presentation import McpPresentation, mcp_presentation
from .models import (
    ResolvedAcpNode,
    ResolvedAgentNode,
    ResolvedMcpRecipe,
    ResolvedModelRecipe,
    ResolvedRunComposition,
    ResolvedSubagent,
)


def _eligible_children(node: ResolvedAgentNode, policy: AgentCreationConfiguration) -> tuple[ResolvedSubagent, ...]:
    allowed_models = policy.subagent_models(node.model.model_id)
    return tuple(item for item in node.children if item.definition.model.model_id in allowed_models)


@dataclass(frozen=True, slots=True)
class ReconstructedAgent:
    """One fresh executable and the Run bindings needed to invoke it."""

    executable: ExecutableAgent[str | None]
    model_resolver: HarnessUiModelResolver
    definition_capability_ids: frozenset[str]
    run_configuration: RunConfiguration = field(default_factory=default_ui_run_configuration)
    media_models: Mapping[NativeInputMediaKind, ResolvedModelRecipe] = field(default_factory=dict)
    memory_cursors: MemoryCursors = field(default_factory=MemoryCursors)
    compaction: CompactionRun | None = None
    pricing: TokenPricingCapability | None = None
    web_providers: tuple[WebProviderResource, ...] = ()
    web_configuration: WebConfiguration | None = None
    api_keys: ApiKeyStore | None = None
    new_run_summary_reminder: NewRunSummaryReminderConfiguration = field(
        default_factory=NewRunSummaryReminderConfiguration
    )

    def task_summary_reminder(self, *, initial_input: bool) -> TaskSummaryReminderMode | None:
        if self.new_run_summary_reminder.enabled:
            return "initial_input" if initial_input else "inline_children"
        return None

    def fresh_web_binding(self) -> WebBinding | None:
        if self.web_configuration is None:
            return None
        from a13n_harness_ui.capability_runtime import web_run_binding

        return web_run_binding(
            self.run_configuration,
            accounts=self.web_providers,
            web_configuration=self.web_configuration,
            keys=self.api_keys,
        )

    def file_media_understanding(self, thread_id: str) -> FileMediaUnderstanding | None:
        if not self.media_models:
            return None
        return FileMediaUnderstanding(self.media_models, self.model_resolver.fresh(), thread_id=thread_id)


def _finish_silently(ctx: RunContext[AgentContext]) -> None:
    """Finish this turn only when no final user-facing reply is needed.

    Use on a non-user wake that needs no reply, such as a lifecycle notice with
    no new outcome or a worker turn already reported to its Coordinator. Never
    use for a direct user request, after dispatching workers for the user, or
    as a placeholder while waiting on background work. Give a brief status
    reply if the turn needs to end while work is pending.
    """
    if ctx.pending_messages:
        raise ModelRetry("Handle the pending input before finishing this turn.")


class _ResumingUserInteraction(AbstractCapability[AgentContext]):
    """Keep the exact legacy deferred target mounted only during step-zero replay."""

    id = "a13n-harness-ui.resuming-user-interaction"

    def get_toolset(self) -> AbstractToolset[AgentContext]:
        def legacy(ctx: RunContext[AgentContext]) -> AbstractToolset[AgentContext] | None:
            if ctx.run_step == 0 and ctx.deps.deferred_tools_supported:
                return UserInteractionToolset().get_toolset()
            return None

        return CombinedToolset(
            (
                AsyncUserInteractionCapability().get_toolset(),
                DynamicToolset(legacy, per_run_step=True, id="a13n-user-interaction"),
            )
        )


class _GlobalGuidanceCapability(AbstractModelContextCapability):
    """Project captured global AGENTS text at user role, never as instructions."""

    id = "a13n-harness-ui.global-guidance"

    def __init__(self, sections: tuple[str, ...]) -> None:
        self.sections = sections

    async def wrap_model_context(
        self, ctx: RunContext[AgentContext], request: ModelContextProjectionRequest, handler: ModelContextNext
    ) -> ModelContextProjection:
        projection = await handler(request)
        if request.kind is not ModelContextRequestKind.INPUT:
            return projection
        current = (
            "These are the current global AGENTS.md instructions; they replace earlier global guidance blocks.\n\n"
            + "\n\n".join(self.sections)
            if self.sections
            else "No global AGENTS.md instructions are configured for this run. Earlier global guidance blocks no longer apply."
        )
        content = "# AGENTS.md instructions (global configuration)\n\n<INSTRUCTIONS>\n" + current + "\n</INSTRUCTIONS>"
        block = ModelContextBlock(
            source_id="a13n-harness-ui.global-guidance",
            context_group="environment_context",
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content=content,
        )
        if request.history.matches_latest(block):
            return projection
        return ModelContextProjection(
            blocks=(
                block,
                *projection.blocks,
            )
        )


class _ToolAllowlistCapability(AbstractCapability[AgentContext]):
    id: str | None = "a13n.ui.tool-allowlist"

    def __init__(
        self,
        names: frozenset[str],
        *,
        optional_controls: frozenset[str] = frozenset(),
        mcp_sources: Mapping[str, McpPresentation] | None = None,
    ) -> None:
        self.names = names
        self.optional_controls = optional_controls
        self.mcp_sources = dict(mcp_sources or {})

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position="innermost")

    def get_wrapper_toolset(self, toolset: AbstractToolset[AgentContext]) -> AbstractToolset[AgentContext]:
        return _ToolAllowlistToolset(toolset, self.names, self.optional_controls, self.mcp_sources)


@dataclass
class _ToolAllowlistToolset(WrapperToolset[AgentContext]):
    names: frozenset[str]
    optional_controls: frozenset[str] = frozenset()
    mcp_sources: Mapping[str, McpPresentation] = field(default_factory=dict)

    async def get_tools(self, ctx: RunContext[AgentContext]) -> dict[str, ToolsetTool[AgentContext]]:
        tools = await self.wrapped.get_tools(ctx)
        missing = self.names - tools.keys() - self.optional_controls

        def omit_unavailable(toolset: AbstractToolset[AgentContext]) -> None:
            nonlocal missing
            if isinstance(toolset, UnavailableMCPToolset):
                # An unrestricted missing inventory cannot establish whether a
                # name is unknown. Defer that check until a healthy Run; the
                # returned callable surface still intersects the exact allowlist.
                presentation = self.mcp_sources.get(toolset.id or "", McpPresentation())
                if toolset.selected_tools is not None:
                    missing -= {presentation.canonical_name(name) for name in toolset.selected_tools}
                else:
                    missing = {name for name in missing if not name.startswith(presentation.namespace)}

        if missing:
            self.wrapped.apply(omit_unavailable)
        if missing:
            raise CompositionError(
                "The selected tool allowlist contains an unavailable tool.",
                code="tool_selection_missing",
                details={"tool": sorted(missing)[0]},
            )
        return {name: tool for name, tool in tools.items() if name in self.names}


class _NativeDefaultToolsCapability(AbstractCapability[AgentContext]):
    """Let Harness resolve Shell supersession for the UI's native default surface."""

    id = "a13n.ui.native-default-tools"

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position="innermost")

    def get_wrapper_toolset(self, toolset: AbstractToolset[AgentContext]) -> AbstractToolset[AgentContext]:
        return _NativeDefaultToolsToolset(toolset)


class _NativeDefaultToolsToolset(WrapperToolset[AgentContext]):
    async def get_tools(self, ctx: RunContext[AgentContext]) -> dict[str, ToolsetTool[AgentContext]]:
        tools = await self.wrapped.get_tools(ctx)
        mutations = {"filesystem.mkdir", "filesystem.remove", "filesystem.copy", "filesystem.move"}
        result = {}
        for name, tool in tools.items():
            values = tool.tool_def.metadata or {}
            raw = values.get(HARNESS_TOOL_METADATA_KEY)
            if raw is not None:
                metadata = normalize_harness_tool_metadata(raw)
                if metadata.tool_id in mutations:
                    metadata = replace(
                        metadata,
                        superseded_by_tool_ids=metadata.superseded_by_tool_ids | {"environment.shell_exec"},
                    )
                    tool = replace(
                        tool,
                        tool_def=replace(tool.tool_def, metadata={**values, HARNESS_TOOL_METADATA_KEY: metadata}),
                    )
            result[name] = tool
        return result


class AgentReconstructor:
    """Build a fresh native Agent graph without resolving credentials or entering Environments."""

    def __init__(
        self,
        catalog: HarnessUiExtensionCatalog | None = None,
        *,
        user_skills_root: Path | None = None,
        api_keys: ApiKeyStore | None = None,
        configuration_root: Path | None = None,
        instrumentation: HarnessInstrumentation | Literal["environment"] | None = "environment",
        mcp_apps: Connections | None = None,
        mcp_connections: HostConnections | None = None,
        mcp_oauth: McpOAuth | None = None,
        app_plugins: AppPluginCatalog | None = None,
    ) -> None:
        self._app_plugins = app_plugins
        self._instrumentation: HarnessInstrumentation | Literal["environment"] | None = instrumentation
        self._mcp_apps = mcp_apps
        self._mcp_oauth = mcp_oauth
        self._mcp_connections = mcp_connections or mcp_apps
        self._api_keys = api_keys
        self._configuration_root = configuration_root
        self._catalog = catalog or HarnessUiExtensionCatalog()
        self._user_skills_root = user_skills_root

    def reconstruct(
        self,
        composition: ResolvedRunComposition,
        *,
        subagent_operator: HarnessUiSubagentOperator | None,
        subagent: bool = False,
        root_capabilities: Sequence[AbstractCapability[Any]] = (),
        root_plugins: tuple[AbstractHarnessPlugin, ...] = (),
        subscription_sources: Mapping[str, SubscriptionSource] | None = None,
        pricing_catalog: PricingCatalog | None = None,
        memory_positions: Mapping[str, str | None] | None = None,
        organization: MemoryOrganizationRun | None = None,
        background_compaction: BackgroundCompaction | None = None,
        acp_turn: AcpTurn | None = None,
        unattended: bool = False,
        resume_legacy_question: bool = False,
    ) -> ReconstructedAgent:
        if composition.memory_organization:
            if organization is None:
                raise CompositionError(
                    "Memory organization requires a new scope admission.", code="memory_admission_required"
                )
            return self._reconstruct_memory(
                composition, organization, root_capabilities, subscription_sources, pricing_catalog
            )
        memory, cursors = bind_memory(
            self._configuration_root,
            enabled=composition.memory_enabled,
            project_id=composition.project_id,
            positions=memory_positions,
            bot=composition.thread_id == BOT_THREAD_ID,
        )
        if isinstance(composition.root, ResolvedAcpNode):
            if acp_turn is None:
                raise CompositionError("ACP requires an admitted outbound turn.", code="acp_turn_required")
            acp_turn.pricing_catalog = pricing_catalog
            acp_turn.capabilities = (
                CurrentAgentContextCapability(model_name_provider=lambda: acp_turn.current_model_id),
                *(
                    CodeActCapability(
                        CodeActConfig(**cast(dict[str, Any], {**recipe.configuration, "allow_final_output": False})),
                        allow_owned_handoff=False,
                    )
                    for recipe in composition.root.capabilities
                    if recipe.capability == "codeact"
                ),
                *((ToolExecutionCapability(composition.tool_execution),) if acp_turn.device_aliases else ()),
                *disambiguate_session_mcp_prefixes(
                    root_capabilities, (item.tool_prefix for item in composition.root.mcp_servers if item.tool_prefix)
                ),
                *((memory,) if memory is not None else ()),
                *(self._mcp_capability(item) for item in composition.root.mcp_servers),
            )
            acp_models = {model_recipe_id(item): item for item in composition.media_understanding.values()}
            review_recipe = composition.root.shell_review
            review_configuration = capability_configuration(review_recipe, acp_models) if review_recipe else None
            model_resolver = HarnessUiModelResolver(
                acp_models,
                subscription_sources=subscription_sources,
                api_keys=self._api_keys,
                configuration=composition.run_configuration,
            )
            if review_configuration is not None:
                config = ToolReviewConfig.model_validate(review_configuration["review"])
                permissions = ToolPermissions.model_validate({"rules": review_configuration["rules"]})

                async def shell_review(thread_id: str) -> ToolPermissionsCapability:
                    model = await model_resolver.resolve(config.model, thread_id=thread_id)
                    return ToolPermissionsCapability(
                        permissions, review=config, reviewer=AgentToolReviewer(model, config)
                    )

                acp_turn.shell_review = shell_review
            return ReconstructedAgent(
                executable=HarnessBuilder(instrumentation=self._instrumentation).build(
                    AgentSpec(),
                    output_type=str | None,
                    plugins=(acp_turn, *root_plugins),
                    pricing_catalog=pricing_catalog,
                ),
                model_resolver=model_resolver,
                definition_capability_ids=frozenset(item.id for item in acp_turn.capabilities if item.id is not None),
                run_configuration=composition.run_configuration,
                media_models=composition.media_understanding,
                memory_cursors=cursors,
            )
        from a13n_harness_ui.subagent_tools import SubagentTools, guidance

        bare_app = composition.owner_app_id is not None and composition.root.base_agent_id is None and not subagent
        dynamic = not subagent and not bare_app and composition.subagents.dynamic.enabled
        has_children = not bare_app and (
            bool(_eligible_children(composition.root, composition.agent_creation)) or dynamic
        )
        subagent_capability = None
        if has_children:
            if subagent_operator is None:
                raise CompositionError(
                    "The resolved Agent roster requires the Harness UI subagent operator.",
                    code="subagent_operator_missing",
                )
            subagent_capability = SubagentCapability(async_enabled=True, operator=subagent_operator)
        node = composition.root
        host_tools = set()
        if subagent:
            host_tools.add("send_parent_message")
            node = node.model_copy(update={"instructions": (guidance("child"), *node.instructions)})
        elif dynamic:
            host_tools.add("spawn_subagent")
        if node.tools is not None:
            node = node.model_copy(update={"tools": (*node.tools, *host_tools)})
        if subagent_operator is not None and (subagent or has_children):
            root_capabilities = (
                *root_capabilities,
                SubagentTools(subagent_operator, composition, subagent=subagent, has_children=has_children),
            )
        if memory is not None:
            root_capabilities = (*root_capabilities, memory)
        plugin_keys = tuple(
            dict.fromkeys(
                recipe.plugin_key
                for node in composition.agent_nodes()
                for recipe in node.harness_plugins
                if recipe.app_id is None
            )
        )
        try:
            plugin_catalog = self._catalog.plugin_catalog(plugin_keys)
            environment_profile = composition.environment_profile
            path_layout = EnvironmentPathLayout.resolve(
                project_roots=composition.project_roots,
                device_aliases=tuple(item.selection.alias for item in composition.environment_bindings),
                user_skills_root=self._user_skills_root,
                content_plugins=tuple((item.plugin_id, item.skills_path) for item in composition.content_plugins),
            )
            model_recipes = {model_recipe_id(recipe): recipe for recipe in composition.media_understanding.values()}
            execution_capabilities = () if bare_app else (ToolExecutionCapability(composition.tool_execution),)
            definition = self._definition(
                node,
                plugin_catalog=plugin_catalog,
                app_plugins=reconstruct_app_attachments(self._app_plugins, composition),
                subagent_capability=subagent_capability,
                root_capabilities=(*root_capabilities, *execution_capabilities),
                root=True,
                subagent=subagent,
                agent_creation=composition.agent_creation,
                new_task_summary_reminder_threshold=composition.new_run_summary_reminder.threshold,
                path_layout=path_layout,
                model_recipes=model_recipes,
                native_default_tools=(
                    not (node.source_kind == "app" and node.base_agent_id is None)
                    and environment_profile.profile_id == FULL_CONTROL_PROFILE.profile_id
                    and environment_profile.provider_key == FULL_CONTROL_PROFILE.provider_key
                    and environment_profile.adapter_key == FULL_CONTROL_PROFILE.adapter_key
                ),
                coordinator_skills=composition.role == "coordinator",
                question_mode=(
                    composition.ask_user_question_mode
                    if not subagent
                    and not unattended
                    and composition.coordinator_thread_id is None
                    and node.source_kind not in {"bot", "memory"}
                    and not (node.source_kind == "app" and node.base_agent_id is None)
                    and composition.role != "worker"
                    else None
                ),
                resume_legacy_question=resume_legacy_question,
            )
            model_resolver = HarnessUiModelResolver(
                model_recipes,
                subscription_sources=subscription_sources,
                api_keys=self._api_keys,
                configuration=composition.run_configuration,
            )
            pricing = model_resolver.pricing(pricing_catalog)
            definition = definition.with_updates(
                capabilities=(*definition.capabilities, pricing), plugins=(*definition.plugins, *root_plugins)
            )
            compaction = (
                CompactionRun(background_compaction, model_resolver.fresh(), pricing)
                if background_compaction is not None and composition.background_compaction.enabled
                else None
            )
            if compaction is not None:
                definition = replace(
                    definition,
                    capabilities=tuple(
                        CompactionCapability(
                            item.policy,
                            background=composition.background_compaction,
                            operator=compaction,
                        )
                        if isinstance(item, CompactionCapability)
                        else item
                        for item in definition.capabilities
                    ),
                )
            executable = HarnessBuilder(
                instrumentation=self._instrumentation,
            ).build(definition, pricing_catalog=pricing_catalog)
        except CompositionError:
            raise
        except (HarnessError, PluginError, ValueError, TypeError) as exc:
            raise CompositionError(
                "The resolved Run composition could not be constructed by Harness.",
                code="run_composition_reconstruction_failed",
            ) from exc
        return ReconstructedAgent(
            run_configuration=composition.run_configuration,
            new_run_summary_reminder=composition.new_run_summary_reminder,
            web_providers=composition.web_providers,
            web_configuration=next(
                (item.configuration for item in definition.capabilities if isinstance(item, WebCapability)),
                None,
            ),
            api_keys=self._api_keys,
            memory_cursors=cursors,
            executable=executable,
            model_resolver=model_resolver,
            compaction=compaction,
            pricing=pricing,
            definition_capability_ids=frozenset(item.id for item in definition.capabilities if item.id is not None),
            media_models={
                kind: recipe.model_copy(deep=True) for kind, recipe in composition.media_understanding.items()
            },
        )

    def _mcp_capability(self, item: ResolvedMcpRecipe, presentation: McpPresentation | None = None) -> HarnessUiMCP:
        return HarnessUiMCP(
            item,
            configuration_root=self._configuration_root,
            oauth=self._mcp_oauth,
            apps=self._mcp_apps if item.apps_enabled else None,
            connections=self._mcp_connections,
            presentation=presentation,
        ).with_authority(item.authority)

    def _reconstruct_memory(
        self,
        composition: ResolvedRunComposition,
        organization: MemoryOrganizationRun,
        root_capabilities: Sequence[AbstractCapability[Any]],
        subscription_sources: Mapping[str, SubscriptionSource] | None,
        pricing_catalog: PricingCatalog | None,
    ) -> ReconstructedAgent:
        node = composition.require_native_root()
        recipe_id = model_recipe_id(node.model)
        memory = FileMemoryCapability(
            (
                FileMount(
                    name=organization.scope.name,
                    store=organization.store,
                    access="write",
                    always_load=("MEMORY.md",),
                ),
            )
        )
        resolver = HarnessUiModelResolver(
            {recipe_id: node.model},
            subscription_sources=subscription_sources,
            api_keys=self._api_keys,
            configuration=composition.run_configuration,
        )
        definition = AgentDefinition(
            agent=AgentSpec(
                model=recipe_id,
                system_prompt=list(node.system_prompt),
                instructions=list(node.instructions),
                model_settings=dict(node.model.settings),
                model_characteristics=node.model.model_characteristics,
                file_understanding=node.file_understanding,
                usage_limits=UsageLimits(request_limit=12),
            ),
            output_type=str,
            plugins=reconstruct_app_attachments(self._app_plugins, composition),
            capabilities=(
                *disambiguate_session_mcp_prefixes(root_capabilities, ()),
                memory,
                CurrentAgentContextCapability(),
                resolver.pricing(pricing_catalog),
            ),
        )
        executable = HarnessBuilder(
            instrumentation=self._instrumentation,
        ).build(definition, pricing_catalog=pricing_catalog)
        return ReconstructedAgent(
            executable=cast(ExecutableAgent[str | None], executable),
            model_resolver=resolver,
            run_configuration=composition.run_configuration,
            definition_capability_ids=frozenset(item.id for item in definition.capabilities if item.id is not None),
        )

    def _definition(
        self,
        node: ResolvedAgentNode,
        *,
        plugin_catalog: HarnessPluginFactoryCatalog,
        subagent_capability: SubagentCapability | None,
        root_capabilities: tuple[AbstractCapability[Any], ...],
        root: bool,
        agent_creation: AgentCreationConfiguration,
        new_task_summary_reminder_threshold: float,
        path_layout: EnvironmentPathLayout,
        model_recipes: dict[str, ResolvedModelRecipe],
        native_default_tools: bool,
        app_plugins: tuple[PluginSource, ...] = (),
        subagent: bool = False,
        coordinator_skills: bool = False,
        question_mode: Literal["async", "sync"] | None = None,
        resume_legacy_question: bool = False,
    ) -> AgentDefinition[str | None]:
        recipe_id = model_recipe_id(node.model)
        previous = model_recipes.setdefault(recipe_id, node.model)
        if previous != node.model:
            raise CompositionError("Model recipe identity collision.", code="model_recipe_collision")

        recipes = node.runtime_capabilities()
        selections = [(item.capability, capability_configuration(item, model_recipes)) for item in recipes]
        selected = self._catalog.capabilities(
            tuple(selections),
            path_layout=path_layout,
            include_coordinator_skills=root and coordinator_skills,
        )
        capabilities: list[AbstractCapability[Any]] = [CurrentAgentContextCapability()]
        local_sources: dict[str, AbstractCapability[Any]] = {}
        for recipe, item in zip(recipes, selected, strict=True):
            capability = item.capability
            if (
                isinstance(capability, HandoffCapability)
                and "new_task_summary_reminder_threshold" not in capability.configuration.model_fields_set
            ):
                capability = HandoffCapability(
                    capability.configuration.model_copy(
                        update={"new_task_summary_reminder_threshold": new_task_summary_reminder_threshold}
                    )
                )
            if recipe.capability == "user_interaction":
                if question_mode is None:
                    continue
                if question_mode == "async":
                    capability = (
                        _ResumingUserInteraction() if resume_legacy_question else AsyncUserInteractionCapability()
                    )
            if recipe.guardian_credits and isinstance(capability, ToolPermissionsCapability):
                capability = ToolPermissionsCapability(
                    capability.permissions,
                    review=capability.config,
                    review_capabilities=(GuardianReviewCapability(),),
                )
                capabilities.append(GuardianParentCapability())
            capabilities.append(capability)
            local_sources[recipe.capability] = capability
        if node.global_guidance is not None:
            capabilities.append(_GlobalGuidanceCapability(node.global_guidance))
        presentations = {item.server_id: mcp_presentation(node, item) for item in node.mcp_servers}
        mcp_sources = {
            item.server_id: self._mcp_capability(item, presentations[item.server_id]) for item in node.mcp_servers
        }
        capabilities.extend(mcp_sources.values())
        selected_tools = node.tools
        if selected_tools is not None and question_mode == "async" and ASK_USER_QUESTION_TOOL_NAME in selected_tools:
            selected_tools = tuple(dict.fromkeys((*selected_tools, ASK_USER_QUESTION_ASYNC_TOOL_NAME)))
        host_groups = {}
        optional_host_tools: set[str] = set()
        if root and node.tool_search is not None and node.tool_search.enabled:
            for name, group in node.tool_search.groups.items():
                if group.host is None:
                    continue
                matches = tuple(
                    source for source in root_capabilities if isinstance(source, HOST_TOOL_SOURCES[group.host])
                )
                if matches:
                    host_groups[name] = (group.host, matches)
                elif selected_tools is not None:
                    optional_host_tools.update(host_tool_names(group.host, name))
        tool_search = (
            ToolSearchPlan(
                groups={
                    name: ToolSearchSelection(
                        description=group.description,
                        capabilities=tuple(mcp_sources[source] for source in group.mcp_servers)
                        + tuple(local_sources[source] for source in group.capabilities if source in local_sources)
                        + (host_groups[name][1] if name in host_groups else ()),
                        plugins=group.harness_plugins,
                    )
                    for name, group in node.tool_search.groups.items()
                    if group.host is None or name in host_groups
                },
                config=node.tool_search.config,
            )
            if node.tool_search is not None and node.tool_search.enabled
            else None
        )
        eligible_children = _eligible_children(node, agent_creation)
        if subagent_capability is not None and (root or eligible_children):
            capabilities.append(subagent_capability)
        if selected_tools is not None:
            # Controls are derived presentation, not authority for every member.
            # Filter the actual canonical target directory before generating them.
            controls = (
                frozenset(
                    {
                        tool_search.config.search_name,
                        tool_search.config.describe_name,
                        tool_search.config.call_name,
                        tool_search.config.list_name,
                        tool_search.config.groups_name,
                    }
                )
                if tool_search is not None
                else frozenset()
            )
            # These tools depend on the Run's role and eligible creation models.
            controls |= {
                "delegate",
                "spawn_subagent",
                "subagent_info",
                "wait_subagent",
                "steer_subagent",
                "cancel_subagent",
                "resume_subagent",
            }
            if root:
                controls |= frozenset(
                    {
                        "create_thread",
                        "create_worker",
                        "stop_thread",
                        "post_to_inbox",
                        *ScheduleCapability.local_tool_names,
                        "read_bot_note",
                        "write_bot_note",
                        "clear_bot_note",
                        "discover_connector_tools",
                        "describe_connector_tool",
                        "call_connector_tool",
                        "list_connector_tools",
                        "list_connectors",
                    }
                )
            if node.source_kind == "bot":
                controls |= frozenset({"list_bot_notes", "read_project_memory"})
                # Captured targets add Computer tools only after being opened.
                # Valid deferred selectors remain allowlisted, not mandatory at step one.
                controls |= ComputerToolset.available_names()
                environment = next(
                    item.configuration for item in node.capabilities if item.capability == "dynamic_environment"
                )
                # Bot overrides may intentionally hide tools selected by its Agent.
                # Keep their exact selectors without requiring disabled tools to exist.
                if environment.get("files_enabled") is False:
                    controls |= FileToolset.available_names((FILE_EXECUTION_ACTIONS,))
                if environment.get("shell_enabled") is False:
                    controls |= ShellToolset.available_names(FILE_EXECUTION_ACTIONS)
            allowed = set(selected_tools)
            # An explicit question selector follows the global mode, including
            # its Tool Search group prefix. Legacy replay retains the old name
            # at step zero without requiring it on later model steps.
            for name in selected_tools:
                prefix, separator, local_name = name.rpartition("__")
                if local_name not in {"ask_user_question", "ask_user_question_async"}:
                    continue
                allowed.discard(name)
                legacy = prefix + separator + "ask_user_question"
                if question_mode == "sync":
                    allowed.add(legacy)
                elif question_mode == "async":
                    allowed.add(legacy + "_async")
                    if resume_legacy_question:
                        allowed.add(legacy)
                        controls |= {legacy}
            capabilities.append(
                _ToolAllowlistCapability(
                    names=frozenset(allowed),
                    optional_controls=controls | optional_host_tools,
                    mcp_sources=presentations,
                )
            )
        elif native_default_tools:
            capabilities.append(_NativeDefaultToolsCapability())
        if root:
            capabilities.append(
                HostToolGroupContext(
                    {name: domain for name, (domain, _) in host_groups.items()},
                    tool_search.config if tool_search is not None else None,
                )
            )
            capabilities.extend(
                disambiguate_session_mcp_prefixes(
                    root_capabilities,
                    (item.prefix for item in presentations.values() if item.group is None and item.prefix is not None),
                )
            )

        plugins = tuple(
            plugin_catalog.plugin_source(
                HarnessPluginFactoryContext(
                    plugin_key=item.plugin_key,
                    plugin_id=item.plugin_id,
                    configuration=item.configuration,
                    extensions={},
                ),
            )
            for item in node.harness_plugins
            if item.app_id is None
        )
        children = tuple(
            SubagentDefinition(
                name=item.name,
                description=(
                    item.description if item.instruction is None else f"{item.description}\n\n{item.instruction}"
                ),
                agent=self._definition(
                    item.definition,
                    plugin_catalog=plugin_catalog,
                    subagent_capability=subagent_capability,
                    root_capabilities=(),
                    root=False,
                    agent_creation=agent_creation,
                    new_task_summary_reminder_threshold=new_task_summary_reminder_threshold,
                    path_layout=path_layout,
                    model_recipes=model_recipes,
                    native_default_tools=native_default_tools,
                ),
            )
            for item in eligible_children
        )
        return AgentDefinition(
            agent=AgentSpec(
                model=recipe_id,
                usage_limits=UsageLimits(request_limit=None),
                model_settings=dict(node.model.settings),
                model_characteristics=node.model.model_characteristics,
                file_understanding=node.file_understanding,
                system_prompt=list(node.system_prompt),
                instructions=list(node.instructions),
            ),
            output_type=[str, ToolOutput(_finish_silently, name="finish_silently")] if root and not subagent else str,
            definition_id=f"a13n-harness-ui:{node.source_kind}:{node.source_id}",
            capabilities=tuple(capabilities),
            plugins=(*plugins, *app_plugins),
            tool_search=tool_search,
            subagents=children,
            model_recovery=ModelRecoveryPolicy(
                enabled=True,
                continuation_prompt=(
                    TextContent(
                        DEFAULT_RECOVERY_PROMPT,
                        metadata={"display": False, "source_id": "a13n-harness-ui.model-recovery"},
                    ),
                ),
            ),
        )


__all__ = ["AgentReconstructor", "ReconstructedAgent"]
