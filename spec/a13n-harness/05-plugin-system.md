# Harness Plugin System

## Design Position

A Harness plugin is trusted, code-first Python middleware around the complete process-local Harness run. It can transform semantic input, emit observations, short-circuit execution, replace a complete result candidate, and contribute ordinary Pydantic AI `AbstractCapability[AgentContext]` instances at Agent construction.

`AgentDefinition.plugins` accepts trusted concrete plugins and lazy `PluginSource` values. An embedding application or Host selects installed package factories, accepts their configuration, and supplies lazy sources to each definition. Harness selects enabled sources before invoking their factories, ordering plugins, binding them, or collecting Capability contributions. Importing the package and constructing a builder do not scan package metadata or load plugins.

Pydantic Capabilities remain the extension point inside the Agent loop. Harness plugins wrap the wider semantic-input-to-complete-result boundary. [Environment Providers](22-provider-subsystem.md#catalogs) and [Environment Run inputs](08-environment-integration.md#run-inputs) have separate selection, state, and lifecycle contracts.

```mermaid
flowchart LR
    Host[Host selects installed keys] --> Catalog[Factory catalog]
    Catalog --> Accepted[Accept package configuration]
    Accepted --> Source[Lazy PluginSource]
    Source --> Definition[AgentDefinition.plugins]
    Direct[Trusted concrete plugins] --> Definition
    Definition --> Gate[Select enabled sources]
    Gate --> Fresh[Construct selected instances]
    Fresh --> Order[Stable-ID ordering]
    Order --> AgentBind[Agent-bound plugins]
    AgentBind --> Caps[Pydantic Capability contributions]
    AgentBind --> RunBind[Fresh run-bound plugins]
    RunBind --> Chain[Input-to-result middleware chain]
    Caps --> Agent[Pydantic AI Agent]
    Chain --> Agent
```

## Package Factory Catalog

A trusted distribution may register a no-argument Harness plugin factory class under `a13n_harness.plugins`:

```toml
[project.entry-points."a13n_harness.plugins"]
"acme.audit" = "acme_harness.plugin:AuditPluginFactory"
```

The entry-point name is the stable plugin factory key. It selects installed integration code; the configured `plugin_id` identifies one concrete instance.

```python
HARNESS_PLUGIN_ENTRY_POINT_GROUP = "a13n_harness.plugins"


@dataclass(frozen=True, slots=True)
class HarnessPluginFactoryReference:
    plugin_key: str
    import_target: str
    distribution_name: str | None
    distribution_version: str | None


@dataclass(frozen=True, slots=True)
class HarnessPluginFactoryRegistration:
    plugin_key: str
    class_module: str
    class_qualname: str
    import_target: str | None
    distribution_name: str | None
    distribution_version: str | None


@dataclass(frozen=True, slots=True)
class HarnessPluginFactoryContext:
    plugin_key: str
    plugin_id: str
    configuration: Mapping[str, JsonValue]
    extensions: Mapping[str, JsonValue]


class HarnessPluginFactory(ABC):
    configuration_model: ClassVar[type[BaseModel] | None] = None
    display_name: ClassVar[str] = ""
    description: ClassVar[str] = ""

    @classmethod
    @abstractmethod
    def plugin_key(cls) -> str: ...

    def validate_configuration(
        self,
        configuration: Mapping[str, JsonValue],
    ) -> BaseModel: ...

    @abstractmethod
    def create_plugin(
        self,
        context: HarnessPluginFactoryContext,
    ) -> AbstractHarnessPlugin: ...


class HarnessPluginFactoryCatalog(
    Mapping[str, HarnessPluginFactory]
):
    def validate_configuration(
        self,
        plugin_key: str,
        configuration: Mapping[str, JsonValue],
    ) -> Mapping[str, JsonValue]: ...

    def create_plugin(
        self,
        context: HarnessPluginFactoryContext,
    ) -> AbstractHarnessPlugin: ...

    def plugin_source(
        self,
        context: HarnessPluginFactoryContext,
        *,
        enabled: bool = True,
    ) -> PluginSource: ...


def discover_harness_plugin_factory_references(
) -> tuple[HarnessPluginFactoryReference, ...]: ...


def build_harness_plugin_factory_catalog(
    *,
    plugin_keys: Iterable[str] = (),
    explicit_factories: Iterable[HarnessPluginFactory] = (),
) -> HarnessPluginFactoryCatalog: ...
```

The public reference, registration, discovery, and catalog-construction values remain the explicit API defined by [Public API and Packaging](14-public-api-and-packaging.md). Metadata discovery does not import target code. Catalog construction validates every requested key and explicit factory, preflights missing names, duplicates, and collisions before loading a target, imports only explicitly selected names, requires a concrete `HarnessPluginFactory` subclass with a no-argument constructor, instantiates it once, and requires its non-blank `plugin_key()` to equal the entry-point name. Explicit factories support embedding and tests without distribution metadata. The immutable catalog records class module and qualified name plus optional entry-point target, distribution, and version provenance. There is no global mutable registration.

Discovery and catalog construction evaluate the interpreter's current package-metadata search path on each call. A trusted Host may publish a complete newly installed distribution to a long-lived process, invalidate Python's import caches, and then discover it or construct a new catalog without restarting the process. An existing catalog retains its factory selection; later builds using its lazy sources still construct fresh plugin instances. An existing executable retains its already constructed concrete plugin graph. The contract supports adding a previously unavailable distribution; it does not define module unloading, reloading, or in-place replacement after an import target has loaded.

Installed metadata is availability, not authorization. The explicit catalog API imports only caller-selected keys. Hosts derive selected keys from their own accepted and enabled selections. An Agent definition, API request, model value, state payload, plugin configuration object, or database row cannot provide an arbitrary `module:object` target.

`HarnessPluginFactoryCatalog.validate_configuration()` detaches one finite JSON object, invokes the selected factory's synchronous side-effect-free typed validator, requires a `BaseModel`, and returns its normalized finite JSON object. This is the trust boundary used by Hosts that accept or persist plugin configuration: unknown fields, unsupported behavior, and credential literals are rejected by the package-owned schema before the configuration becomes accepted state. `HarnessPluginFactoryContext` captures detached, immutable JSON for `configuration` and `extensions`. Each is a finite object with string keys, at most 1 MiB in compact UTF-8 JSON and a maximum nesting depth of 64. Keys, instance IDs, and top-level extension namespaces are non-blank strings of at most 200 characters without surrounding whitespace. Namespace meaning belongs to the Host and plugin; extensions carry data only. `create_plugin()` selects the factory by key, calls it once with fresh detached JSON values, and requires an `AbstractHarnessPlugin` whose exact `plugin_id` matches the context. It does not bind, order, or globally register the result. Catalog failures use stable `PluginError` codes: `plugin_factory_key_invalid`, `plugin_factory_missing`, `plugin_factory_duplicate`, `plugin_factory_target_invalid`, `plugin_factory_load_failed`, `plugin_factory_context_invalid`, `plugin_factory_configuration_invalid`, `plugin_factory_failed`, and `plugin_factory_result_invalid`. Safe details contain only bounded keys, IDs, and distribution fields, never configuration or extension values, object representations, credentials, raw exception text, or private installation paths. These catalog errors suppress standard chaining of raw validation, target, metadata, constructor, and factory exceptions; callers receive the stable stage code rather than a traceback path to untrusted content.

`HarnessPluginFactory.configuration_model` optionally declares the package-owned Pydantic model. The default `validate_configuration()` calls that model's `model_validate()`; a factory must either declare a model or override the validator. Existing custom validators remain supported. New factories put field validation and normalization in the model so the declared model is the single source for accepted configuration and editor schemas. Hosts derive schemas with `configuration_model.model_json_schema(mode="validation")`, matching the Provider definition convention. Optional `display_name` and `description` class attributes supply static, public, credential-free text; their defaults are empty. No separate schema or description method is registered. Catalog construction does not generate editor schemas or validate configuration. A Host may fall back to JSON editing for absent or unrepresentable schemas without affecting plugin loading or authoritative backend validation. Model validation and schema generation perform no external I/O.

A factory owns its configuration semantics. Validation performs no external I/O, resolves no credential, and returns only normalized serializable configuration. Construction receives that normalized value and must return a plugin suitable for ordinary Agent binding and concurrent executable use. Mutable per-Agent or per-run state still follows `for_agent()` and `for_run()`; package construction does not weaken those lifecycle requirements.

## Builder Application

A Host calls `validate_configuration()` at its acceptance boundary, then supplies the accepted configuration to `HarnessPluginFactoryCatalog.plugin_source()` or `create_plugin()`. Source construction captures the accepted context and defers lookup and plugin creation until an enabled source is selected. Neither path revalidates through the factory's schema, which may distinguish authored aliases from normalized field names. A disabled source can reference an unselected factory.

For each root or child definition, the builder validates unique non-blank IDs across concrete plugins and lazy sources, including disabled sources. It captures the activation, invokes each enabled source once, and orders and binds the resulting plugins in the ordinary pipeline. Builds using the same source construct fresh plugin instances; an executable retains its bound plugin graph. Plugins can contribute Agent-bound Capabilities, so this selection is fixed at build time and applies for every Run of that executable.

## Plugin Contract

```python
@dataclass(frozen=True, slots=True)
class PluginOrdering:
    position: Literal["outermost", "innermost"] | None = None
    wraps: tuple[str, ...] = ()
    wrapped_by: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()


class AbstractHarnessPlugin(ABC):
    @property
    def plugin_id(self) -> str: ...

    def get_ordering(self) -> PluginOrdering: ...

    def for_agent(self) -> AbstractHarnessPlugin: ...

    async def for_run(
        self,
        context: AgentContext,
    ) -> AbstractHarnessPlugin: ...

    def get_capabilities(
        self,
    ) -> Sequence[AbstractCapability[AgentContext]]: ...

    async def wrap_run(
        self,
        exchange: PluginRunExchange,
        call_next: PluginRunNext[Any],
    ) -> HarnessRunResult[Any]: ...
```

A stable non-blank `plugin_id` identifies one configured middleware instance. It is an ordering and lookup key, not authority. Several instances of the same concrete plugin type are allowed when their IDs differ.

`for_agent()` returns the reentrant instance owned by the executable. `for_run()` returns the instance used by one invocation. An immutable reentrant plugin may return itself; mutable or scoped behavior returns a fresh replacement. Each replacement must preserve the exact concrete type, ID, and effective ordering of its source. This prevents a run from changing the built graph while allowing normal internal state binding.

## Explicit Selection

```python
@dataclass(frozen=True, slots=True)
class PluginSource:
    plugin_id: str
    factory: Callable[[], AbstractHarnessPlugin]
    enabled: bool = True

    @classmethod
    def from_plugin(
        cls, plugin: AbstractHarnessPlugin, *, enabled: bool = True
    ) -> PluginSource: ...


@dataclass(frozen=True, slots=True)
class PluginActivation:
    enabled_ids: frozenset[str]
    disabled_ids: frozenset[str]

    def is_enabled(self, plugin_id: str) -> bool: ...
```

Direct objects normalize to enabled sources. `PluginSource.from_plugin()` allows explicit selection of an already constructed object; its prior import and construction are not undone. A disabled source receives no ordering, Agent binding, contribution, Run binding, middleware, or disable callback. Harness does not unload Python objects.

Selection is per definition. A child's IDs and sources are independent of its parent. Hosts apply their own authority ceilings when constructing each definition's sources. Changing policy creates a new executable for the next Run. An existing Run retains its original activation through turns and internal recovery; resuming durable work under that same selection is a Host responsibility.

## Ordering

The Harness orders plugins once at build time:

1. Validate every value as `AbstractHarnessPlugin` and require unique non-blank IDs.
2. Validate `wraps`, `wrapped_by`, and `requires` references against the complete configured set.
3. Add outermost and innermost tier edges.
4. Add explicit wrapper edges; `requires` asserts presence without adding an edge.
5. Perform a stable topological sort using definition order as the tie-breaker.
6. Reject self references, unknown references, contradictions, and cycles.
7. Call `for_agent()` in final outer-to-inner order and validate every replacement.

Plugin ordering is independent from Pydantic `CapabilityOrdering`. Capability contributions enter Pydantic's ordinary composition and are ordered by Pydantic AI.

## Capability Contribution

Each Agent-bound plugin may contribute zero or more ordinary `AbstractCapability[AgentContext]` instances. The Harness calls `get_capabilities()` exactly once after `for_agent()`, validates the original values, and retains exact plugin-instance ownership before appending contributions after explicit `AgentDefinition.capabilities`. Outer-to-inner plugin order and per-plugin contribution order are preserved. An optional per-Agent `ToolSearchPlan` selects these contributions by exact plugin ID without requiring plugin-specific presentation configuration or changing middleware/run binding; [ToolSearch composition](07-tool-execution.md#grouped-toolsearch-discovery) owns that build-only presentation step.

Contributed Toolsets can use the [public Tool Guidance API](14-public-api-and-packaging.md#tool-guidance-api) to share surface-aware rendering between the prompt and Tool Search discovery.

A contributed Capability that needs its run-bound plugin stores only the stable `plugin_id`. During its own Pydantic run binding it resolves the plugin through:

```python
ctx.deps.plugins.require(plugin_id, ExpectedPluginType)
```

It must not retain a mutable Agent-bound plugin prototype for concurrent use. A plugin contributes Agent-loop tools, Toolsets, guidance, settings, or hooks only through its ordinary Capability contribution; those values do not become hidden peer `AgentDefinition` inputs.

## Run Binding and BoundPluginContext

For each invocation Harness creates one `BoundPluginContext` with the executable's immutable activation and fresh `PluginSharedState`, places it on `AgentContext`, and sequentially calls `for_run(context)` in final outer-to-inner order. `activation` and `shared` are available during binding. Peer instance lookup remains unavailable until every replacement passes validation and Harness atomically freezes the complete index; no plugin observes a partial mixture of Agent- and Run-bound instances.

```python
class BoundPluginContext:
    @property
    def activation(self) -> PluginActivation: ...

    @property
    def shared(self) -> PluginSharedState: ...

    @property
    def ordered(self) -> tuple[AbstractHarnessPlugin, ...]: ...

    def get(
        self,
        plugin_id: str,
    ) -> AbstractHarnessPlugin | None: ...

    def require[PluginT: AbstractHarnessPlugin](
        self,
        plugin_id: str,
        expected_type: type[PluginT],
    ) -> PluginT: ...
```

Lookup checks both stable ID and expected public type. `PluginSharedState.write(namespace, value)` replaces one Run-local value; `read(namespace, expected_type)` returns the same typed object or `None` when absent, and rejects a type mismatch. Plugin authors own namespaced keys and mutation of shared values. Scratch values can be ordinary trusted Python objects and are neither serialized nor restored. Separate and concurrent Runs receive independent stores. Explicit persistence uses `AgentContext.state` instead.

The context contains no provider registry, cleanup callbacks, durable state, or stream control.

## Middleware Contract

```python
@dataclass(frozen=True, slots=True)
class PluginRunExchange:
    input: SemanticRunInput
    context: AgentContext

    def with_input(
        self,
        value: SemanticRunInput,
    ) -> PluginRunExchange: ...

    async def export_current_state(self) -> HarnessState: ...


class PluginRunNext[OutputT]:
    async def __call__(
        self,
        exchange: PluginRunExchange,
    ) -> HarnessRunResult[OutputT]: ...
```

`wrap_run` is an async execution/result wrapper, not an event iterator. `PluginRunNext` is one-shot: a plugin may await it at most once, or short-circuit by returning its own `HarnessRunResult`. Input flows outer-to-inner and validated complete results flow inner-to-outer. A plugin may:

- replace semantic input while preserving the trusted `AgentContext`;
- emit validated Harness extensions through `exchange.context.events.emit()`;
- short-circuit before the Pydantic Agent starts;
- translate an explicitly handled error;
- replace the complete `HarnessRunResult` candidate.

Plugins do not intercept, rewrite, suppress, or manufacture native stream events or terminal success. The Run consumes its bounded event channel independently of plugin progression, including emissions before `call_next`, after its result, and on short-circuit paths. Slow public consumption applies backpressure; stopping the consumer wakes blocked emitters. Binding occurs before consumption starts, so pre-start emissions are bounded and overflow fails rather than waiting for a consumer that does not yet exist.

Already emitted events cannot be retracted. The [event contract](12-events-observability-and-usage.md) owns canonical production, validation, child forwarding and producer observation. Presentation changes belong in the Host's replay-stable Stream Protocol processor before the common live/persisted display fold, not in execution middleware.

The Harness validates output typing, message suffix, state schema, run correlation and result combinations on first acceptance and for each replacement candidate. Passing through the same accepted `HarnessRunResult` instance preserves that validation; its public views are detached, and plugins use `replace()` or return a new candidate to change the outcome. Result subclasses are normalized and validated through their public views. Native Pydantic `AbstractCapability.wrap_run` remains its separate upstream API.

## Post-run hooks and forked inference

Use `wrap_run` to collect terminal facts that require live Run resources. Store the facts on the run-bound plugin instance or in `PluginSharedState`. A delivered `completed`, `suspended`, or `failed` result exposes `HarnessRunStream.post_run` when an enabled run-bound plugin overrides `post_run`. Cancellation, missing terminal delivery, and runs without such plugins expose no session.

The Host invokes `PostRunSession.run()` after its settlement boundary. The session invokes the same bound instances in inner-to-outer order, independently of detached tool execution. `PluginPostRunContext` carries the Run and Thread IDs, instance identity, final result, shared scratch, `ForkedAgent`, the original metadata overlaid with settlement metadata, and the optional Host usage reporter for separately metered hook work. The session is process-local and single-use. Ordinary exceptions are grouped after all hooks run; cancellation propagates immediately. A hook failure does not change the delivered result or its continuation.

`ForkedAgent` exposes its definition, `can_replay_prefix`, `settled_model_id`, and `complete_text(prompt, *, source="plugin_post_run")`. Harness captures the last eligible request and response of the outer native Run. A newer ineligible request invalidates the prefix. The fork appends the prompt without changing main conversation history or context occupancy. Replay preserves the declared function, output, and native tools and the original thinking settings for prompt cache compatibility. Harness strips live metadata from function and output tools, declares output schemas as ordinary function declarations for replay, and sets `tool_choice="none"` when the request declares tools. Gemini replays with native tools are ineligible because its tool choice governs only function calls. Replay streams a single request over HTTP when the settled OpenAI request used WebSocket. Raw request overrides, persistent provider conversations or containers, provider-managed caches, and background requests make a prefix ineligible. Harness checks the merged model settings again after resolution.

The fork uses the original model resolver unless the Host supplies an override. `complete_text` returns `None` for an ineligible prefix (including ACP), an incomplete response, a tool call, empty text, or invalid text markers. It accepts a completed response with finish reason `stop` or no reported finish reason. Usable text preserves its original whitespace. The fork meters inference in a separate usage scope with no Run request limits. A Host can supply a `usage_reporter` when invoking the session. The prefix, session, and instance scratch are never serialized or recovered.

## Trusted Result and State Composition

Plugins are trusted in-process code. A plugin may intentionally transfer, replace, remove, or synthesize a well-formed `HarnessState` as part of a complete result replacement. The Harness validates the result's public structure and state schema, but it does not prove where state bytes came from, require identity with the inner candidate, require use of `export_current_state()`, or require `state.message_history` to equal `result.all_messages()`.

`exchange.export_current_state()` is the convenience for obtaining the Harness-owned latest complete live boundary. It is not a provenance token or mandatory authorization path. A plugin that composes state directly owns the semantic correctness of that transfer under the trusted-plugin boundary.

`AgentContextState` remains the typed convenience for Capability-owned namespaces during normal execution. The Harness does not add cryptographic fingerprints, candidate allowlists, state-origin registries, or malicious-plugin defenses around trusted Python code.

## Input Placement

Plugin middleware starts after the run Environment is entered, the optional `RunInputFactory` has completed, semantic input is normalized, and fresh run plugins are bound. It runs before the inner Pydantic Agent invocation.

A plugin can inspect the actual semantic input and use trusted collaborators or `AgentContext.environment`. It cannot replace the `AgentContext`, Agent Identity, or entered Environment. The current code-first input contract is owned by [Input, Model, and Output Boundaries](16-input-model-and-output.md).

## Result and Cleanup Placement

The inner path returns one accepted result candidate. Each wrapper passes through that candidate or returns a replacement for validation before an outer plugin observes it. A later outer failure retains the nearest accepted outcome. A replacement that never returns, including when its wrapper's `finally` raises, does not supersede that outcome.

On normal completion, async wrappers unwind inner-to-outer, including their `finally` blocks. The Harness then drains accepted events through the terminal Environment fence and closes remaining run resources before publishing `HarnessRunResultEvent`. Plugin and native cleanup occurs in the task that entered the async scopes. External cancellation remains pending across cleanup even if cleanup code suppresses an injected `CancelledError`.

If middleware or cleanup fails after a valid candidate exists, `RunCleanupError.outcome` retains that nearest immutable candidate and no terminal event is published. If no candidate exists, the original error propagates after cleanup. Independent cleanup failures remain available through a `RunCleanupError` in its exception chain, which also retains the original cause or unsuppressed context.

## State and Continuation

Plugins have no separate generic durable state system. A plugin may:

- contribute a Capability that uses a stable `AgentContextState` namespace;
- transform the complete `HarnessState` at the trusted result boundary;
- keep durable provider or Host state outside the Harness.

Run-bound plugin objects disappear at teardown. Process-local mutable state is never resumed by object identity.

## Trust Boundary

Imported plugin code executes with Harness process authority. Type checks, stable ordering, and result validation protect composition mistakes; they do not sandbox Python. A plugin can access process resources directly and can intentionally violate higher-level policy unless the deployment isolates that process.

Untrusted or separately governed behavior belongs behind a tool, Environment, model, or other feature-specific protocol. The Harness defines no universal remote-plugin RPC layer.

## Failure Semantics

| Failure                                            | Outcome                                                                    |
| -------------------------------------------------- | -------------------------------------------------------------------------- |
| Invalid or oversized factory input                 | Context construction or configuration acceptance fails                     |
| Missing, duplicate, or invalid selected factory    | Catalog construction fails before Agent composition                        |
| Factory failure, invalid result, or mismatched ID  | Build fails before the affected executable is returned                     |
| Invalid plugin value, blank/duplicate ID           | Build fails                                                                |
| Unknown ordering reference or cycle                | Build fails deterministically                                              |
| Agent/run replacement changes type, ID, or order   | Build or run setup fails                                                   |
| Invalid Capability contribution                    | Build fails                                                                |
| Reused continuation                                | `PluginError`                                                              |
| Replaced trusted context or invalid semantic input | Inner path fails before Pydantic work                                      |
| Invalid result candidate                           | `PluginError`; nearest earlier valid candidate is retained when one exists |
| Middleware or cleanup failure after a candidate    | `RunCleanupError` retains the candidate and withholds terminal delivery    |

## Boundaries

| Concern                                                 | Owner                                  |
| ------------------------------------------------------- | -------------------------------------- |
| Direct concrete plugin construction                     | Trusted embedding code or Host adapter |
| Plugin configuration source, selection, and persistence | Host or embedding application          |
| Context extensions and their namespaced meaning         | Producing Host and consuming plugin    |
| Selected package factory loading and result validation  | Harness catalog and selecting caller   |
| Factory-specific configuration semantics                | Owning plugin package                  |
| Ordering, binding, middleware, and validation           | Harness                                |
| Agent-loop hooks and Capability lifecycle               | Pydantic AI                            |
| Configuration persistence and artifact trust/locks      | Host or embedding deployment           |
| Desired Environment mounts and provider lifecycle       | Host and owning Environment provider   |
| Durable completion and checkpoint selection             | Host                                   |

## Trade-offs

### Complete-result Freedom vs. Provenance Enforcement

Trusted plugins can implement caching, state migration, handoff, and policy transformations without artificial state-origin restrictions. This means state semantics are part of the plugin's trusted contract rather than something the Harness can prove structurally.
