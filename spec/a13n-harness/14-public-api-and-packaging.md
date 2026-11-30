# Public API and Packaging

## Design Position

`a13n-harness` is distributed as `a13n-harness`. Its public API is async for execution and run-scoped cleanup, while Agent and Model construction is synchronous and code-first. It exposes native Pydantic AI types where upstream already owns the semantics and adds only the process-local definition, context, plugin, state, model-integration, recovery, event, and result boundaries shared by embedded and hosted callers.

The package does not expose a serialized Agent-definition language, compiler, or universal extension framework. Hosted systems reconstruct trusted direct Python inputs through their own adapters and call the same public builder as embedded applications. The Harness plugin boundary additionally owns one narrow versioned preferred YAML or supported JSON document and Build Context that can select factory classes during explicitly enabled builder construction. Harness owns [Environment execution definitions, connections, operations, and state codecs](08a-environment-execution.md), while [Service owns management](../a13n-service/06a-environment-management.md); Run execution accepts Host-owned Environment sources, opens executions on first use, and adds mount policy, routing, tools, and context. Public `EnvironmentMount.mount_path` optionally assigns a Host-selected aggregate/model-facing root while keeping `working_directory` and every Provider call in the provider-local namespace; the complete compatibility and routing contract belongs to [Environment Integration](08-environment-integration.md#run-inputs).

Public `EnvironmentState`, `EnvironmentConnector`, `EnvironmentExecution`, and single-target operation types belong to `a13n_harness.environment`, alongside source/mount integration. Harness Provider definitions construct execution connectors only. Service management types and factories are not Harness exports. There is no independent Environment distribution; package and import compatibility are defined by [Environment Execution](08a-environment-execution.md#compatibility).

## Browser API

`a13n_harness.capabilities` exports `BrowserUseCapability`. Its owning `browser` module exposes the `BrowserBackend` protocol, observation/element/tab values, action types, and browser errors. `browser.cdp.Chromium` owns the CDP runtime; `browser.scope.CdpBrowserBackend` owns reusable tab scopes and the standalone `connect(cdp_url)` context manager. `cdp-use` is a normal dependency; browser installation and process provisioning remain Host-owned. [Browser Use](23-browser-use.md) defines these boundaries.

## Tool Guidance API

`a13n_harness.guidance` exposes `GuidanceFragment` and `ToolGuidance` to built-in and third-party Toolsets. A fragment supplies plain Markdown text and optional `any_of` and `all_of` tool-name tuples. Both nonempty conditions must hold; a one-element `all_of` selects a single tool. A fragment without requirements applies whenever its Toolset has a surviving tool.

Create one `ToolGuidance` declaration and return `guidance.render(ctx, toolset=self)` from the owning Toolset's `get_instructions`. The renderer returns a static instruction part or `None`, honors the effective Run switch, and uses the prepared inventory. Without a prepared manager, function and external Toolsets use their declared names by default. Tests or embedders can override those names with `fallback`. Each declaration caches text by the relevant available names and reference root. Hosts that supply a static page under the reference root can set `reference_page` and mark detail fragments with `reference=True`; other delivery keeps details inline. See [operational guidance](09-context-and-memory.md#file-backed-operational-guidance).

## Root Public Surface

`a13n_harness.builder` owns `AgentDefinition`, `HarnessBuilder`, `SubagentDefinition`, `DelegationContextPolicy`, `SubagentIdentityPolicy`, and `derive_child_identity`. `a13n_harness.execution` exposes `ExecutableAgent` and `HarnessRunStream`; `a13n_harness.live` owns `HarnessLiveStream`. The execution module does not re-export construction APIs. The package root lazily exposes these values from their owners. Business-output adaptation is package-private.

The package root is a closed primary code-first facade. It exports only the values needed to define, build, run, observe, continue, and compose an Agent through the ordinary path:

| Group                         | Root exports                                                                                                                                                                                                                                                                                         |
| ----------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Version                       | `__version__`                                                                                                                                                                                                                                                                                        |
| Definition and build          | `AgentSpec`, `ModelCapability`, `HarnessModelCharacteristics`, `ImageInputPolicy`, `UrlInputSupport`, `VideoInputPolicy`, `VideoUrlType`, `AgentDefinition`, `HarnessBuilder`, `ExecutableAgent`, `SubagentDefinition`, `DelegationContextPolicy`, `SubagentIdentityPolicy`, `derive_child_identity` |
| Context and identity          | `RunBindings`, `AgentContext`, `AgentIdentityRef`, `AgentInstanceRef`, `AgentInstanceContext`                                                                                                                                                                                                        |
| Input                         | `NativeRunInput`, `RunInputValue`, `SemanticRunInput`, `ContentItem`, `ContentMetadata`, `RunInputFactory`, `RunPreparationContext`, `DeferredToolResume`                                                                                                                                            |
| Environment selection         | `EnvironmentEntry`, `EnvironmentSource`, `EnvironmentMount`                                                                                                                                                                                                                                          |
| Direct plugins                | `AbstractHarnessPlugin`, `PluginSource`, `PluginActivation`, `PluginOrdering`, `PluginPostRunContext`, `PostRunSession`, `ForkedAgent`                                                                                                                                                               |
| Model and recovery            | `infer_model`, `RunModelResolver`, `ModelRecoveryPolicy`, `ToolRecoveryMode`                                                                                                                                                                                                                         |
| Observation                   | `HarnessInstrumentation`, `HarnessObservationContext`, `HarnessTraceContent`, `InputTextEvent`, `InputMediaEvent`                                                                                                                                                                                    |
| State, execution, and results | `HarnessState`, `StateStore`, `StoredRef`, `HarnessRunStream`, `HarnessLiveStream`, `HarnessRunResult`, `SafeFailure`, `AgentStreamEventProtocol`, `HarnessEvent`, `HarnessExtensionEvent`, `HarnessRunResultEvent`, `HarnessStreamEvent`                                                            |
| Errors                        | `HarnessError`, `DefinitionError`, `IdentityError`, `InputError`, `ModelResolutionError`, `PluginError`, `RunCleanupError`, `RunError`, `StateError`                                                                                                                                                 |

`a13n_harness.__all__` is exactly this table. Feature-family APIs remain public through their owning stable modules rather than being duplicated at the package root. Important routes include:

| Module                               | Owned surface                                                                                                                                                                                        |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `a13n_harness.capabilities`          | First-party Capability families and public Host boundaries, including the subagent operator                                                                                                          |
| `a13n_harness.capability_types`      | `CapabilityTypeCatalog` and declarative Capability registration                                                                                                                                      |
| `a13n_harness.compaction`            | `CompactionBasis`, `CompactionInput`, `CompactionResult`, `CompactionOperation`, `CompactionOperator`, `CompactionModelRequest`, `generate_compaction`, `apply_compaction`, `compaction_disposition` |
| `a13n_harness.context`               | Advanced run context, built-subagent, Skill-path, and tool-metadata values                                                                                                                           |
| `a13n_harness.environment`           | Mount policy, provider-neutral Run-local operations, and Environment Run Extension contracts                                                                                                         |
| `a13n_harness.environment.advanced`  | Explicit Run-local runtime construction over the same Environment mount inputs                                                                                                                       |
| `a13n_harness.environment.providers` | Advanced Host binding scopes, exact runtime mount ceilings, and entered aggregate contracts                                                                                                          |
| `a13n_harness.events`                | Event emission helpers and typed first-party payloads                                                                                                                                                |
| `a13n_harness.filters`               | First-party content, image, cold-start, and integrity filters                                                                                                                                        |
| `a13n_harness.mcp`                   | Host-prepared `MCPServer`, `StartupErrorPolicy`, `InitializationRetryClient`, unavailable inventories, Toolset callbacks, HTTP initialization-status hook and MCP context-header integration         |
| `a13n_harness.providers.memory`      | Memory store contracts, file format, local directory store, and Memory Provider definitions                                                                                                          |
| `a13n_harness.providers.model.oauth` | Codex login supplements and Grok OAuth sources, flows, lifecycle, and Model construction                                                                                                             |
| `a13n_harness.model_catalog`         | Official model catalog values                                                                                                                                                                        |
| `a13n_harness.model_context`         | Model-context middleware and projection contracts                                                                                                                                                    |
| `a13n_harness.models`                | Provider inference, request headers, transport, settings, and self-healing                                                                                                                           |
| `a13n_harness.observation`           | Observation configuration constants and advanced instrumentation values                                                                                                                              |
| `a13n_harness.plugin_configuration`  | Ambient YAML, JSON, and environment configuration plus Build Context                                                                                                                                 |
| `a13n_harness.plugin_factories`      | Plugin factory discovery and catalogs                                                                                                                                                                |
| `a13n_harness.plugins`               | Complete plugin middleware protocol                                                                                                                                                                  |
| `a13n_harness.pricing`               | Bundled/current pricing catalogs and model-cost Capability family                                                                                                                                    |
| `a13n_harness.token_pricing`         | Selected-model-ID cost valuation against complete pricing entries                                                                                                                                    |
| `a13n_harness.state`                 | Advanced context and Capability state values                                                                                                                                                         |
| `a13n_harness.tools`                 | Tool recovery declarations, managed tool invocation, and event helpers                                                                                                                               |
| `a13n_harness.toolsets`              | First-party reusable Toolsets, including the standard async subagent dispatcher                                                                                                                      |
| `a13n_harness.model_calls`           | `ModelCall`, `ModelCallCheck`, `ModelCallCheckError`                                                                                                                                                 |
| `a13n_harness.usage`                 | Usage attribution, ledger, and `intersect_usage_limits`                                                                                                                                              |

`a13n_harness.models.codex` exports `CodexRequestModel`. The Model authentication feature exports `CodexLoginFlow`, `CodexLoginResult`, and the Codex device flow alongside Grok credential/source values, OAuth and refresh primitives, bounded errors, and `build_grok_model()`. Native Codex credential, source, provider, and ordinary browser-flow APIs are imported directly from `pydantic_ai.providers.openai_codex`; there are no compatibility aliases or parallel refresh APIs. Its lifecycle and Host boundary belong to [Model Authentication](16a-model-authentication.md).

`a13n_harness.execution_identity.format_execution_header(kind, name, execution_id, state)` is the shared model-facing formatter for subagent results/messages and tool results/notifications. Async subagent results are delivered automatically by the Host, which owns wake eligibility; Harness supplies parent guidance. The complete contract belongs to [Delegation and Subagents](11-delegation-and-subagents.md).

A value is not private merely because it is absent from the root facade. Its owning module and that module's documented exports are the canonical import route. Removing duplicate root re-exports keeps discovery bounded and prevents unrelated feature families from becoming one coupled compatibility surface. The public async-subagent boundary is imported from `a13n_harness.capabilities`: `SubagentCapability`, `SubagentOperator`, `SubagentOperatorContext`, `SubagentToolCallContext`, `SubagentDelegationPlan`, and the standard request/result/view models. `AsyncSubagentToolset` and the standard Environment Shell Toolset are available from `a13n_harness.toolsets`; the private inline executor and Run process controller are not public operator implementations.

Grouped discovery is imported as `ToolSearchCapability`, `ProxyToolSearchConfig`, `ToolSearchGroup`, `ToolSearchPlan`, and `ToolSearchSelection` from `a13n_harness.capabilities`. `ToolSearchCapability(groups=..., config=...)` installs concrete sources; each group descriptor supplies a native Toolset or Capability and a description. Alternatively, `AgentDefinition.tool_search` accepts an immutable build plan whose selections reference existing concrete Capabilities and exact Harness plugin instance IDs. Both use the same composition semantics. There is no separately installed public grouping wrapper. These are code-first composition APIs; they do not add a built-in declarative `AgentSpec` registration. Their behavior belongs to [Tool Execution](07-tool-execution.md#grouped-toolsearch-discovery).

File memory APIs are imported from `a13n_harness.capabilities`: `FileMemoryCapability`, `FileMount`, `MemoryCursors`, `FileMemoryLimits`, `DEFAULT_FILE_GUIDE`, `FILE_MEMORY_CAPABILITY_ID`, and the tool keys `FILE_TOOL_KEYS` and `FileToolKey` that select the offered tools. The store contract is imported from `a13n_harness.providers.memory`: `FileStore`, `SearchableFileStore`, `FileEntry`, `FileText`, `Changes`, `FullResync`, `GrepMatch`, `Origin`, `MemoryAccess`, `MemoryErrorCode`, `MemoryStoreError`, `FileFormat`, `validate_path`, `validate_directory`, `describe`, and `DirectoryFileStore`. The file tools' Toolset is internal to the Capability. Behavior belongs to [File Memory](21-file-memory.md).

Record memory APIs are imported from `a13n_harness.capabilities`: `RecordMemoryCapability`, `RecordMount`, `RecordMemoryLimits`, `DEFAULT_RECORD_GUIDE`, `RECORD_MEMORY_CAPABILITY_ID`, and the tool keys `RECORD_TOOL_KEYS` and `RecordToolKey`. The store contract and Memory Providers are imported from `a13n_harness.providers.memory`: `RecordStore`, `MemoryRecord`, `RecordPage`, `validate_record_text`, `MemoryProviderDefinition`, `BUILT_IN_MEMORY_PROVIDERS`, `MEM0_PLATFORM`, `MEM0_OSS`, `Mem0PlatformConfiguration`, `Mem0OSSConfiguration`, and `Mem0Credential`. The record tools' Toolset is internal to the Capability. Behavior belongs to [Record Memory](21a-record-memory.md).

Tool permission APIs are imported from `a13n_harness.tools`: `ToolIdentity`, `ToolIdentityToolset`, `source_tool_id`, `ToolPermissions`, `ToolPermissionsCapability`, and `ToolApprovalContext`. Generic review APIs are imported from `a13n_harness.capabilities`: `ToolRiskLevel`, `ToolReviewPolicy`, `ToolReviewRule`, `ToolReviewConfig`, `ToolReviewer`, `AgentToolReviewer`, `ToolReviewRequest`, `ToolReviewAssessment`, `ToolReviewResult`, and `ToolReviewError`. `ToolPermissionsCapability` is the sole permission/review Capability; review values and implementations are collaborators, not separately registered Capabilities. `WebDomainPolicy` is public from `a13n_harness.capabilities.web` for Host transports that enforce domain checks at each redirect. Behavior belongs to [Tool Execution](07-tool-execution.md#tool-permissions-and-review) and [Web Resources](09-context-and-memory.md#media-documents-and-web-resources), not the package root.

## ACP client API

`a13n_harness.acp` exports `AcpSessionRuntime`, `AcpSessionSetup`, `AcpEnvironmentClient`, `AcpRunBinding`, `AcpHostToolBridge`, `AcpHostToolScope`, `AcpChannel`, `AcpTransport`, `StreamChannel`, `LocalStdioTransport`, `connect_streams`, `AcpError`, `AcpUpdate`, `ConfigOption`, `PromptBlock`, and `SteeringOutcome`. The package root does not re-export ACP APIs. See [External ACP sessions](25-acp.md) for ownership and compatibility.

## Build API

```python
@dataclass(frozen=True, slots=True)
class AgentDefinition[OutputT]:
    agent: AgentSpec
    output_type: OutputSpec[OutputT] | None
    definition_id: str = <UUID>
    model: Model | None = None
    capabilities: tuple[AbstractCapability[AgentContext], ...] = ()
    plugins: tuple[AbstractHarnessPlugin, ...] = ()
    tool_search: ToolSearchPlan | None = None
    subagents: tuple[SubagentDefinition, ...] = ()
    model_recovery: ModelRecoveryPolicy = ModelRecoveryPolicy()

    def with_updates(
        self,
        updates: Mapping[str, object] | None = None,
        /,
        **overrides: object,
    ) -> Self: ...


class HarnessBuilder:
    def __init__(
        self,
        *,
        capability_type_catalog: CapabilityTypeCatalog | None = None,
        build_context: HarnessBuildContext | None = None,
        configured_plugins_enabled: bool | None = None,
        instrumentation: HarnessInstrumentation | Literal["environment"] | None = "environment",
        gateway_provider_factory: GatewayModelProviderFactory | None = None,
        self_healing_enabled: bool = True,
    ) -> None: ...

    @overload
    def build[OutputT](
        self,
        definition: AgentDefinition[OutputT],
        /,
        *,
        pricing_catalog: PricingCatalog | None = None,
    ) -> ExecutableAgent[OutputT]: ...

    @overload
    def build[OutputT](
        self,
        spec: AgentSpec,
        /,
        *,
        output_type: OutputSpec[OutputT],
        definition_id: str | None = None,
        model: Model | None = None,
        capabilities: Sequence[AbstractCapability[AgentContext]] = (),
        plugins: Sequence[AbstractHarnessPlugin] = (),
        tool_search: ToolSearchPlan | None = None,
        subagents: Sequence[SubagentDefinition] = (),
        model_recovery: ModelRecoveryPolicy | None = None,
        pricing_catalog: PricingCatalog | None = None,
    ) -> ExecutableAgent[OutputT]: ...

    @overload
    def build(
        self,
        spec: AgentSpec,
        /,
        *,
        output_type: None,
        definition_id: str | None = None,
        model: Model | None = None,
        capabilities: Sequence[AbstractCapability[AgentContext]] = (),
        plugins: Sequence[AbstractHarnessPlugin] = (),
        tool_search: ToolSearchPlan | None = None,
        subagents: Sequence[SubagentDefinition] = (),
        model_recovery: ModelRecoveryPolicy | None = None,
        pricing_catalog: PricingCatalog | None = None,
    ) -> ExecutableAgent[dict[str, JsonValue]]: ...
```

`HarnessBuilder` accepts at most one exact immutable custom Capability type catalog constructed by trusted Host code; `None` selects the canonical empty catalog. It also accepts one optional immutable `HarnessBuildContext`, an optional `configured_plugins_enabled` call-site override, an Observation selection, and an optional `GatewayModelProviderFactory` used by its default string-model inference path. Instrumentation is fixed across the recursively built executable graph; the default `"environment"` selection resolves bounded Harness policy and Host-configured global providers, explicit `HarnessInstrumentation` supports trace-only, metrics-only, and combined profiles, and explicit `None` keeps Harness Observation inert regardless of environment. The complete level/content/metric contract belongs to [Harness Observation](19-observation-model.md#instrumentation-contract). An explicit context bypasses ambient source discovery; the override may enable or disable that context without changing its source, and enabling requires a contained configuration. Without a context, `None` follows the disabled-by-default environment switch, while `True` or `False` lets a trusted Host explicitly choose behavior for the executable it is creating. When enabled, the builder loads one bounded preferred YAML or supported JSON plugin document, imports only enabled factory keys into its own catalog, and creates fresh configured plugins for every recursively built definition. The decision is fixed before Agent construction; `run()` and `stream()` cannot partially toggle it. The detailed plugin contract belongs to [Harness Plugin System](05-plugin-system.md#builder-application).

`build()` accepts either an already assembled `AgentDefinition` or an `AgentSpec` plus the same code-first construction inputs. The explicit-output overload returns `ExecutableAgent[OutputT]`; the `output_type=None` overload requires `AgentSpec.output_schema` and returns `ExecutableAgent[dict[str, JsonValue]]`. String model selection belongs to `AgentSpec.model`, while the optional `model=` argument accepts only a concrete Model and is mutually exclusive with that selection. `AgentSpec.with_updates()` is the public immutable preset-refinement operation: it deep-copies retained and replacement values, accepts field names and serialization aliases, performs exact top-level replacement, and validates the complete result before build. `AgentDefinition.with_updates()` applies the corresponding exact replacement to the complete process-local definition while preserving constructor-specific copy and native-object identity semantics. Every overload uses the one build-time construction contract in [Agent Definition and Build](03-agent-definition-and-build.md). Function tools and Toolsets enter only through native Capabilities. Apart from the typed gateway Provider seam, the builder accepts no arbitrary factory, import target, or Environment provider configuration.

## Run Bindings

```python
@dataclass(frozen=True, slots=True)
class RunBindings:
    instance: AgentInstanceContext
    environment: EnvironmentRuntime | None = None
    model_resolver: RunModelResolver | None = None
    model_call_check: ModelCallCheck | None = None
    usage_reporter: UsageReporter | UsageDeltaReporter | None = None
    toolset_instructions: bool | None = None
    deferred_tools_supported: bool = True
    capabilities: tuple[
        AbstractCapability[AgentContext], ...
    ] = ()
    web: WebBinding | None = None
    document_converter: DocumentConverter | None = None
    file_media_understanding: MediaUnderstandingProvider | None = None
    object_store: ObjectStore | None = None
    skill_selection: frozenset[str] | None = None
    task_state: TaskStateBinding | None = None
    tool_execution: ToolExecutionRuntime | None = None
    codeact_state: CodeActStateOwner | None = None
    client_toolsets: tuple[ClientToolsetDefinition, ...] | None = None
    metadata: Mapping[str, JsonValue] = field(default_factory=dict)
    model_context: ModelContextMiddleware | None = None
    observation: HarnessObservationContext | None = None
    tool_result_directory: str | None = None
    state_store: StateStore | None = None

    @classmethod
    def embedded(
        cls,
        *,
        identity: AgentIdentityRef | None = None,
        environment: EnvironmentRuntime | None = None,
        model_resolver: RunModelResolver | None = None,
        model_call_check: ModelCallCheck | None = None,
        usage_reporter: UsageReporter | UsageDeltaReporter | None = None,
        toolset_instructions: bool | None = None,
        deferred_tools_supported: bool = True,
        model_context: ModelContextMiddleware | None = None,
        capabilities: Sequence[
            AbstractCapability[AgentContext]
        ] = (),
        web: WebBinding | None = None,
        document_converter: DocumentConverter | None = None,
        file_media_understanding: MediaUnderstandingProvider | None = None,
        object_store: ObjectStore | None = None,
        skill_selection: frozenset[str] | None = None,
        task_state: TaskStateBinding | None = None,
        tool_execution: ToolExecutionRuntime | None = None,
        codeact_state: CodeActStateOwner | None = None,
        client_toolsets: tuple[ClientToolsetDefinition, ...] | None = None,
        metadata: Mapping[str, JsonValue] | None = None,
        observation: HarnessObservationContext | None = None,
        tool_result_directory: str | None = None,
        state_store: StateStore | None = None,
    ) -> RunBindings: ...
```

`AgentIdentityRef` accepts fixed `issuer` and `subject` values plus arbitrary non-blank string claims supplied as keyword arguments. Its immutable `claims` view, `get_claim()`, and `require_claim()` are the public generic access surface; `user_id` and `agent_id` are conventional claim keys rather than fixed fields. Claim order does not affect identity equality. Claims contain no credential and are not restored from `HarnessState`.

`RunBindings` values are fresh trusted inputs for one logical Harness Run. `deferred_tools_supported` selects Host support rather than deriving it from lineage. Built-in inline execution explicitly disables deferred tools under the [child execution contract](11-delegation-and-subagents.md#host-owned-deferred-support). Collection and metadata values are copied into immutable views. Thread identity remains State-owned: a trusted Host selects it through `HarnessState.new(thread_id=...)` or derives a distinct branch through `HarnessState.fork(thread_id=...)`, never through fresh bindings. Ordinary callers supply `EnvironmentSource` or `EnvironmentMount` objects through explicit `run()`/`stream()` arguments; a fixed-target connector can be wrapped as a source. Advanced Hosts can instead supply a fresh runtime through `RunBindings.environment`; Environment Run Extensions enter through that runtime's `extensions` argument, as defined by [Environment Integration](08-environment-integration.md#explicit-host-runtime-construction). Async subagent mode and its stable `SubagentOperator` remain definition-selected by `SubagentCapability`; the operator receives only an immutable authorized plan and detached parent correlation. Run-local shell observations requires no operator and accepts no process collaborator through bindings. `observation` is the optional bounded `HarnessObservationContext` projected only onto the logical-run span under the [Observation contract](19-observation-model.md#attribute-model); it is distinct from arbitrary model-facing or integration metadata. `RunBindings.embedded()` creates an embedded identity and optional advanced integrations; when a Run supplies neither Environment source inputs nor an explicit runtime, normalization creates an empty bound facade and exposes no Environment tools. `toolset_instructions` is the optional runtime override for the Harness `AgentSpec.toolset_instructions` default; it controls only Toolset-owned instructions as defined by [Context and Working State](09-context-and-memory.md#toolset-instruction-enablement). `model_resolver` is the explicit run-scoped model-selection seam. It accepts an async callable conforming structurally to `RunModelResolver`; no subclass or registration is required. The callable resolves a logical string to a native Model or raises, and when absent the thin resolver calls Harness `infer_model()` with the builder's optional gateway Provider factory. `model_context` is the optional fresh Host wrapper around this run's model-context projection chain defined by [Context and Working State](09-context-and-memory.md#model-context-projection-contract).

The specialized `a13n_harness.objects` module exposes the `ObjectStore` protocol, `ObjectInfo` and `ObjectStoreError`. `RunBindings.object_store` is the current-run scoped Host dependency consumed by `ObjectStoreCapability`; [Object Store](24-object-store.md) owns retention and reference transport.

The specialized `a13n_harness.model_calls` module exposes:

```python
@dataclass(frozen=True, slots=True)
class ModelCall:
    call_id: str
    continuation_of: str | None
    harness_run_id: str
    model_run_id: str | None
    agent_instance_id: str
    parent_agent_instance_id: str | None
    delegation_id: str | None
    model_id: str | None
    model_name: str
    provider_name: str
    source: str
    tool_id: str | None
    tool_call_id: str | None


@runtime_checkable
class ModelCallCheck(Protocol):
    async def check(self, call: ModelCall) -> RequestBudget | None: ...
```

`RunBindings.usage_reporter` accepts a borrowed `UsageReporter` with async `report(snapshot: UsageSnapshot)` for complete detached accounting state, or `UsageDeltaReporter` with async `report_delta(delta: UsageDelta)` for changed contributions and scope progress. Delta delivery takes precedence if both methods exist. `a13n_harness.usage` owns these protocols, `UsageScope`, `UsageDelta`, `UsageSnapshot`, `RunUsageSummary`, and validated snapshot selection/restoration. [Reporting Boundary](12-events-observability-and-usage.md#reporting-boundary) owns acknowledgement and retry semantics. `resume_usage=True` preserves a matching single-writer scope explicitly; default calls start fresh accounting. See [Context Usage Snapshot](12-events-observability-and-usage.md#context-usage-snapshot). Neither collaborator is serialized or grants execution authority.

`ModelCallCheckError` is a `RunError` with code `model_call_check_failed` that preserves authoritative refusal across built-in optional auxiliary paths.

`model_call_check` is the optional awaited, content-free Host invocation check defined by [Events and Usage](12-events-observability-and-usage.md#model-invocation-checks-and-identity). It is a fresh process-local collaborator, never serialized State or a substitute for model resolution.

`RunBindings.capabilities` contains invocation-policy and upstream MCP Capabilities and is passed to every internal `ModelAttempt`. Feature-specific providers and overrides instead use the explicit typed fields above, captured on the logical-run `AgentContext` before Capability preparation. `WebBinding` and `TaskStateBinding` are passive frozen values without Capability IDs, ordering, or source provenance. The selected feature Capability consumes its field at the earliest lifecycle phase it requires; a binding never installs that feature. Missing required dependencies, incompatible values, and unsupported orphan bindings fail before dependent behavior. Stateful internal active replacements stay Run-local and are reused across recovery and compaction. Stateless Media, Documents, and Web definitions contribute native dynamic Toolsets that read the current Run's typed dependencies after checking definition provenance and finalized ownership; they do not cache a run-bound Capability or own provider lifetime. `None` means no override; an empty Skill set or client-tool tuple explicitly clears the selection. A stable definition-selected operator cannot be replaced by a run Capability or binding. Provider lifetime is Host-owned, and no live collaborator enters continuation State. The Harness exposes no generic dependency registry or role-name lookup. Environment inputs use the explicit Run arguments or the advanced runtime binding, never `RunBindings.capabilities`; `DynamicEnvironmentCapability` can be omitted without changing adapter entry or trusted Run-local routing.

`SkillsCapability()` uses the canonical optional workspace source owned by [Skills and Discovery](09-context-and-memory.md#skills-and-discovery). `SkillManager.default(additional_sources=...)` retains that source before explicit Host additions, while passing another `SkillManager` replaces the default source composition. `SkillSource.catalog(files=...)` and `SkillMaterializer.materialize(files=...)` use only the public `FileOperator` boundary. `SkillSource.roots` and `SkillManager.roots` expose the configured canonical absolute FileOperator paths. `SkillManager.scan(files=...)` is the direct non-virtual mode for a caller-controlled FileOperator. `SkillManager.scan_environment(environment=...)` captures mount-incarnation-pinned file scopes and returns `BoundSkillCatalog`; both Environment-aware Hosts and `SkillsCapability` use that method without constructing another Agent loop. `BoundSkillCatalog.require_current()` fences only the routes represented by its items. These are separate explicit operations: neither dispatches to or retries through the other. `SkillsCapability(mcp_servers=...)` adds [MCP skills](09-context-and-memory.md#skills-over-mcp) at Run freeze; the typed `BoundSkillCatalog.mcp_items` projection is separate from the mount-bound `items` field.

`RunBindings.tool_result_directory` selects an optional canonical absolute Environment path for Run-private tool result files. It is captured on `AgentContext`, grants no file authority, and is not restored from State. The [tool output contract](07-tool-execution.md#dispatch-retry-and-results) owns default placement, explicit-sink failure, and cleanup.

`RunBindings.state_store` optionally binds the Host store that exported state references large binary content and retained inline child states through, under the [Host state store contract](10-snapshot-and-resume.md#host-state-store). Inline children inherit it, and it is not restored from State.

`RunBindings.skill_selection` is the optional Host override consumed only by a definition-selected `SkillsCapability`. Its immutable exact-name set chooses a subset of the conflict-resolved discovered catalog for one logical run. Absence selects the complete catalog, while an explicit empty set selects none. It carries no source, file, package, or activation authority and is reconstructed independently for resumed and child runs.

## Executable API

```python
class ExecutableAgent[OutputT]:
    definition: AgentDefinition[OutputT]
    subagents: SubagentCollection

    async def compact(
        self,
        *,
        previous_state: HarnessState,
        instruction: str | None = None,
        environment: EnvironmentSource | EnvironmentMount | None = None,
        environments: Mapping[str, EnvironmentSource | EnvironmentMount] | None = None,
        default_environment: str | None = None,
        bindings: RunBindings | None = None,
        resume_usage: bool = False,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunResult[str]: ...

    async def run(
        self,
        input: RunInputValue | None = None,
        *,
        input_factory: RunInputFactory | None = None,
        bindings: RunBindings | None = None,
        environment: EnvironmentSource | EnvironmentMount | None = None,
        environments: Mapping[str, EnvironmentSource | EnvironmentMount] | None = None,
        default_environment: str | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunResult[OutputT]: ...

    def stream(
        self,
        input: RunInputValue | None = None,
        *,
        input_factory: RunInputFactory | None = None,
        bindings: RunBindings | None = None,
        environment: EnvironmentSource | EnvironmentMount | None = None,
        environments: Mapping[str, EnvironmentSource | EnvironmentMount] | None = None,
        default_environment: str | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunStream[OutputT]: ...

```

`ToolRecoveryMode`, exported from `a13n_harness`, is `Literal["declared", "never", "always"]`. `tool_recovery` selects replay or unknown-result closure as defined by [Restored Pending Tool Calls](10-snapshot-and-resume.md#restored-pending-tool-calls). It replaces `execute_pending_tools`; migrate `False` to `"never"`, `True` to `"always"`, and `"auto"` to `"declared"`. The default is declaration-based recovery.

`a13n_harness.tools.recovery_retryable(function_or_tool)` returns a native `Tool` carrying the recovery-retryable declaration. It supports decorator and function-call syntax. Existing tools are copied with their settings and other metadata preserved; the helper does not mutate its argument or wrap the execution function. `RECOVERY_RETRY_SAFE_METADATA_KEY` remains available for native tool metadata integrations.

An immediate input and `input_factory` are mutually exclusive. Omitting both passes no new user input, which permits continuation from imported messages. `deferred_resume` is a separate Harness correlation envelope around native Pydantic requests and results rather than user content. It requires a compatible prior state and current tool surface; after preflight, only its native results are consumed by the first `ModelAttempt`. A supplied `RunUsage` remains the one accumulator shared across all internal `ModelAttempt` values; otherwise the Harness creates a fresh value. Native `UsageLimits` retain their public configuration type. Harness enforces model limits against current attributed accounting at the public Model boundary, including restored scope usage; native tool-call enforcement retains the shared accumulator. Explicit Host baseline usage participates in enforcement but is not added again to the local public summary.

`run()` consumes the canonical stream internally, runs its [post-run session](05-plugin-system.md#post-run-hooks-and-forked-inference) after stream exit when present, and returns the sole terminal result. Hook exceptions propagate to the caller after settlement. `stream()` returns a lazy single-entry async context manager and single-consumer async iterator. `ExecutableAgent` is immutable reusable build output and has no independent async lifecycle: it owns no entered Model, plugin, Capability, client, or child resource. Every resource-bearing lifetime belongs to a `HarnessRunStream` or to the caller that supplied the resource.

## Stream API

```python
class HarnessRunStream[OutputT](
    AsyncIterator[HarnessStreamEvent[OutputT]]
):
    thread_id: str
    run_id: str

    @property
    def context(self) -> AgentContext: ...

    @property
    def result(self) -> HarnessRunResult[OutputT] | None: ...

    @property
    def post_run(self) -> PostRunSession | None: ...

    @property
    def outcome(self) -> HarnessRunResult[OutputT] | None: ...

    @property
    def pending_deferred_input(self) -> DeferredToolResume | None: ...

    @property
    def diagnostic_error(self) -> BaseException | None: ...

    @property
    def usage(self) -> RunUsageSummary: ...

    def cancel(self) -> None: ...

    async def steer(
        self, input: RunInputValue, *, input_id: str | None = None, immediate: bool = False,
    ) -> str: ...

    async def export_state(self) -> HarnessState: ...
```

Context entry allocates the Harness Run ID, restores the selected State-owned Thread ID or generates initial State, registers inert Environment sources, atomically publishes the initial mount set, optionally builds input, creates `AgentContext`, binds plugins, and prepares the outer plugin invocation. Dependent use calls the Host source's `ensure_ready()` and opens its returned connector once for that mount. Portable `environment_states` never restores a source or live execution, and export never activates unused mounts; the Host owns authoritative state and target preparation. Trusted Run-local mutation remains valid until the terminal fence across every `ModelAttempt` and recovery backoff. No model or tool work begins until iteration reaches the inner Pydantic path.

The stream has exactly one consumer and forbids concurrent `__anext__()` calls. It yields normalized `HarnessEvent` values followed by at most one `HarnessRunResultEvent`. Public root event sequence numbers are assigned on delivery and remain monotonic from zero; execution plugins do not rewrite events.

`result` remains `None` until the terminal event is actually yielded. After shutdown, `outcome` exposes the nearest validated terminal candidate, including when cleanup failure or external cancellation prevented delivery; before shutdown it is `None`. This is the same candidate authority used by `RunCleanupError.outcome`, not a success receipt. Hosts recovering a suspended candidate preserve its state and deferred requests together and still propagate the original failure or cancellation. Leaving the context earlier establishes the terminal fence and closes resources without synthesizing a normal result. `cancel()` is idempotent and interrupts pre-start, active-attempt, or recovery-backoff work. While active, `export_state()` includes Environment state collection linearized with mount publication. After close it returns the detached shutdown checkpoint, or raises an explicit state-unavailable error if capture failed. `diagnostic_error` exposes the terminal exception only to trusted in-process Hosts for private diagnostics; it is not part of `SafeFailure`, events, state, or any serialized result.

`steer()` accepts one non-empty native `RunInputValue`, returning an enqueue identity. Ordinary steering uses public `RunContext.enqueue(..., priority="asap")`. An optional Host `input_id` (1–256 characters, default a random ID) identifies incorporation in history; `a13n_harness.capabilities.steering.steering_input_ids(messages)` reads those identities. Accepted inputs remain in ordered pending state until canonical history proves incorporation. Existing state export retains pending inputs and restores them without duplicating delivered identities. `immediate=True` requests phase-aware handoff after accepting input: primary model requests are preempted, while tools settle their native batch cooperatively under the [immediate steering contract](06-execution-context-and-lifecycle.md#immediate-steering). The enqueue identity confirms acceptance; canonical history confirms incorporation. It retains the logical Run and does not consume model-recovery retries.

The Harness exposes no cross-thread marshalling, when-idle queue, safe-pause state machine, durable command receipt, exactly-once reconciliation, or Pydantic private run handle. Run-local Environment mutation is not a durable command protocol and cannot change Host Environment association. External mount authorization and durable desired-mount semantics remain Host concerns.

## Result

```python
class HarnessRunResult[OutputT]:
    @property
    def thread_id(self) -> str: ...
    @property
    def run_id(self) -> str: ...
    @property
    def status(
        self,
    ) -> Literal["completed", "suspended", "failed", "cancelled"]: ...
    @property
    def output(self) -> OutputT | None: ...
    @property
    def state(self) -> HarnessState | None: ...
    @property
    def usage(self) -> RunUsageSummary: ...
    @property
    def usage_records(self) -> tuple[UsageRecord, ...]: ...
    @property
    def failure(self) -> SafeFailure | None: ...
    @property
    def suspend_reason(
        self,
    ) -> Literal["deferred"] | None: ...
    @property
    def deferred(self) -> DeferredToolRequests | None: ...

    def all_messages(self) -> tuple[ModelMessage, ...]: ...
    def new_messages(self) -> tuple[ModelMessage, ...]: ...
    def replace(self, ...) -> HarnessRunResult[Any]: ...
    def raise_for_status(self) -> None: ...
    def output_or_raise(self) -> OutputT: ...
    def output_json(self) -> JsonValue: ...
```

`DeferredToolRequests` and `DeferredToolCall` are Harness public types; `DeferredToolResults` is a native re-export. Each pending entry contains `model_call`, `target_call`, and `target_identity`; see [Approval and Deferred Calls](07-tool-execution.md#approval-and-deferred-calls) for correlation, overrides, and compatibility.

All mutable values are copied on construction and access, including the complete nested `RunUsageSummary` and mixed-source usage records. `all_messages()` and `new_messages()` decode detached copies. `replace()` preserves Thread and Run correlation and message views while allowing trusted middleware to replace terminal fields.

Valid field combinations are:

| Status      | Required                                                         | Excluded                                      |
| ----------- | ---------------------------------------------------------------- | --------------------------------------------- |
| `completed` | state, usage, output compatible with the built `OutputSpec`      | failure, suspension reason, deferred requests |
| `suspended` | state, usage, `suspend_reason="deferred"`, and deferred requests | output, failure                               |
| `failed`    | usage and `SafeFailure`; state when export succeeded             | output, suspension reason, deferred requests  |
| `cancelled` | usage; optional latest state                                     | output, failure, suspension reason, deferred  |

A completed output may legitimately be `None` when the output contract permits it. A result's private message view is independent from the optional continuation state under the trusted plugin contract; structural validation does not impose state provenance or equality.

`raise_for_status()` returns only for completion. `output_or_raise()` preserves a valid `None` output instead of using truthiness. `output_json()` projects completed output to detached finite JSON using the Run's business-output contract, including declared serializers. Projection is lazy and may fail without changing the native outcome; consumers own omission, redaction, and size limits. `replace()` retains the process-local output contract, and Harness rebinds every accepted plugin candidate to the active executable's contract. A manually constructed result outside execution has only runtime structured-type serialization, not erased declaration metadata.

## Events

`a13n_harness.events` exports `InputTextEvent`, `InputMediaEvent`, and the annotation-preserving `input_events` projection; the event payloads contain strings or payload-free media descriptors rather than native provider-content objects. `a13n_harness` re-exports both input event classes. `a13n_harness.model_context` exports `user_prompt_content` for native prompt inspection. `a13n_harness.capabilities` exports native `CompactionSummaryEvent`. `a13n_harness.toolsets.events` exports native `FileEditAppliedEvent`, `HandoffSummaryEvent`, and `ShellStatusEvent`. [Events and Usage](12-events-observability-and-usage.md) owns their content and lifecycle contracts.

```python
class HarnessEvent(BaseModel):
    thread_id: str
    run_id: str
    sequence: int
    occurred_at: datetime
    event: AgentStreamEvent | HarnessExtensionEvent


class HarnessRunResultEvent(BaseModel):
    thread_id: str
    run_id: str
    sequence: int
    occurred_at: datetime
    result: HarnessRunResult[Any]
```

Ordinary events wrap validated public Pydantic AI stream events. Every event and result exposes the selected `thread_id` directly, so callers retain Thread correlation even when no result State is available. A terminal result event is emitted only after all Run resources close successfully. The event is a process-local completion observation, not a Host durable commit.

## Errors

```python
class SafeFailure(BaseModel):
    code: str
    message: str
    details: dict[str, JsonValue] = {}
    retry_hint: Literal[
        "none", "new_run", "dependency_change"
    ] = "none"
```

`HarnessError` subclasses represent stable caller-facing failures. Original exceptions remain protected causes only where the owning boundary permits their ordinary traceback rendering. Harness plugin configuration, metadata, import, constructor, and factory boundaries suppress raw exception chaining because those exceptions may contain configuration values, credentials, or private paths. Environment entry and operation errors retain only the Provider package's bounded safe code and details while native failures remain protected causes. `SafeFailure` is the bounded terminal projection and contains no traceback or arbitrary object.

| Condition                                         | Public behavior                                                        |
| ------------------------------------------------- | ---------------------------------------------------------------------- |
| Definition, binding, input, or plugin setup error | Raise typed `HarnessError` before a result                             |
| `UsageLimitExceeded`                              | Failed result with `code="usage_limit_exceeded"`                       |
| Recognized terminal Agent execution failure       | Failed result with `code="agent_run_failed"`                           |
| Exhausted enabled semantic recovery               | Failed result with `code="model_recovery_exhausted"`                   |
| Supported native deferred output                  | Suspended result with `suspend_reason="deferred"`                      |
| Unsupported Run runtime deferral                  | Complete denied tool results; the same Run continues                   |
| Unsupported Run terminal deferred output          | Failed result with `code="deferred_tools_unsupported"`                 |
| Requested/native cancellation                     | Cancelled result when consumed through the normal stream               |
| External task cancellation                        | Propagate `asyncio.CancelledError` after cleanup                       |
| Trusted-code failure without a safe mapping       | Propagate after cleanup                                                |
| Failure after a valid candidate                   | Raise `RunCleanupError` carrying the nearest valid immutable candidate |

## Packaging and Compatibility

The base distribution depends on Pydantic, the full Pydantic AI distribution, and the Pydantic AI extras required by its common direct-model and realtime Provider integrations, together with the OpenTelemetry API used by the public tracer/meter provider, no-op signal, span, and metric boundaries, `genai-prices` for normalized usage-dimension pricing, Pydantic Monty for optional run-local restricted CodeAct execution, PyYAML for restricted package/configuration data, and `a13n-envd-client` for Harness-owned EIP execution adapters. Harness owns optional execution vendor SDK integrations; Service declares its management dependencies independently. A base installation therefore includes the upstream client dependencies for Anthropic, OpenAI, Google, Bedrock, Bedrock Mantle, Cohere, Groq, Hugging Face, Mistral, OpenRouter, and xAI, including supported realtime clients; OpenAI-compatible Providers reuse the installed OpenAI client. Credentials, endpoints, and Provider selection remain explicit caller configuration and package presence never enables a Provider. Local URL and stdio MCP composition requires no separate Harness extra; selecting a server remains explicit Agent definition behavior. The Harness does not configure the OpenTelemetry SDK, exporters, collector clients, Langfuse, or Logfire; a dependency made available by the full upstream distribution does not activate its integration. The wheel contains the official model catalog and Harness pricing replacement data. Module import loads no plugin or provider target, reads no environment variable or external file, scans no entry point, performs no network request, reads no credential, and configures no global instrumentation; package-local catalogs load lazily on explicit access or Builder default-cost construction. Harness plugin discovery/loading occurs through the explicit catalog API or an explicitly enabled builder/context loader. A disabled default builder reads only the enable variable and performs no file, metadata, or target access. Provider-package catalog loading remains an explicit Host operation outside Harness.

The public Python API, Harness Observation registry, Harness state envelope, Provider definitions and Environment provider-state codecs, Pydantic message codec, plugin contract, and model recovery rules evolve independently. The package tracks the repository-selected compatible Pydantic AI release and relies only on documented public Agent, Capability, Model, Toolset, instrumentation, message, deferred, event, output, and usage APIs.

Additional third-party provider factories, hosted adapters, managed-tool policy integrations, media/document converters, web/Web Provider clients, the OpenTelemetry SDK/exporters, and Langfuse or Logfire activation remain optional Host composition. Built-in Environment definitions ship in the base distribution and follow the [execution backend boundary](08b-environment-providers.md#execution-backend-boundary): Direct Local, Docker, and E2B retain native Files & Shell adapters; the general Envd route composes the shared EIP execution implementation for execution policy enforcement and advanced operations. Vendor SDK extras support only the responsibilities of their selected route, including target validation and connection setup; an optional SDK dependency does not authorize another native Agent execution backend. Built-in target management remains Service-owned. Importing Harness or any Provider metadata initializes no SDK, subprocess, or resource, and a Provider whose extra is absent fails with a bounded configuration error when it is actually opened. Local Envd receives one exact Host-resolved executable through its runtime collaborator; the Host can use Harness executable-resolution support, while download/install policy remains Host-owned and the low-level EIP client performs neither resolution nor launch. Selecting a concrete optional Capability validates its required dependencies at construction and fails locally with a bounded configuration error; unrelated Harness imports and Agents remain usable.

Harness middleware packages may register factory classes under `a13n_harness.plugins`. Installed Environment Providers export a `ProviderManifest` under `a13n_harness.providers.plugins` and are loaded only through the Host's explicit selection. Explicit catalog APIs import only selected names into immutable catalogs. An opted-in builder constructs its own Harness plugin catalog from enabled document entries; it never scans or applies an Environment catalog. Provider resolution and adapter construction remain explicit Host operations, while every other extension remains direct code-first composition. There is no process-global registration or import-time auto-enable behavior.

## Boundaries

| Concern                                               | Owner          |
| ----------------------------------------------------- | -------------- |
| Agent loop and native extension primitives            | Pydantic AI    |
| Public facade, plugin document, and process-local run | Harness        |
| Durable Agent definitions, artifact locks, execution  | Host           |
| Provider and Environment implementation               | Owning package |

## Trade-offs

### Small Code-first Facade vs. a Universal Schema

The facade preserves native Python composition and type fidelity. Hosted products must own stable schemas and adapters rather than expecting the library to serialize arbitrary extension objects.

### Async Execution vs. Sync Construction

Execution and cleanup are async because providers perform I/O. Construction remains synchronous; an explicitly enabled plugin context may perform bounded local file and package-metadata I/O before Agent composition.

Connector integrations use `a13n_harness.providers.connector` for the immutable `ConnectorProviderDefinition`, `a13n_harness.providers.ProviderCatalog` for host selection, `.contracts` for protocol values and `.builtins.COMPOSIO` for the native definition. These modules import no Service storage or orchestration. Direct hosts supply vendor configuration/credentials and external account correlation; Service adds tenant authority, encrypted account records, and dispatch checks around the same native operations. See [Service providers](../a13n-service/08-providers.md) for the shared protocol versus managed authority boundary.

Connector application browsing uses `ConnectorProviderRuntime.discover_connectors(query=..., cursor=..., limit=...)`, returning `ConnectorPage` with `ConnectorSummary` items and an opaque continuation. It reads one bounded provider page, preserves provider ordering and forwards search, rather than collecting a complete directory. `discover_connector(key)` returns the full `DiscoveredConnector`, including availability and setup schema. Composio reads authorization configurations filtered to that toolkit only for detail/setup. Hosts migrating from the tuple-returning discovery interface must follow `next_cursor` only when another page is needed and obtain setup fields from the detail operation. Full tool discovery retains its independent aggregate bounds.
