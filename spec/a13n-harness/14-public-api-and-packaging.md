# Public API and Packaging

## Design Position

Harness exposes a code-first Python API. Agent and Model construction is synchronous; execution and Run-scoped cleanup are asynchronous. Native Pydantic AI types own the Agent loop, extensions, messages, output, and usage primitives. Harness owns the build, binding, execution, recovery, and observation boundaries that embedded applications and hosted systems share.

Hosted systems reconstruct trusted Python inputs through their own adapters and call the same builder as embedded applications. Durable Agent definitions and artifact selection belong to the Host. Harness has no serialized Agent-definition language, compiler, or general-purpose extension loader.

## Browser API

`a13n_harness.capabilities` exposes the Browser Use Capability. Its `browser` module owns the backend protocol and browser values, with CDP runtime and tab-scope entrypoints under `browser.cdp` and `browser.scope`. `cdp-use` is a base dependency; the Host installs and provisions the browser. See [Browser Use](23-browser-use.md) for the authority and lifecycle of those entrypoints.

## Tool Guidance API

`a13n_harness.guidance` exposes `GuidanceFragment` and `ToolGuidance` for built-in and third-party Toolsets. A fragment supplies Markdown and optional `any_of` and `all_of` tool-name conditions. Both nonempty conditions must hold. A fragment without requirements applies when its Toolset has a surviving tool.

The Toolset's `get_instructions` returns `guidance.render(ctx, toolset=self)`. The renderer honors the Run switch and uses the prepared inventory, returning a static instruction part or `None`. Without a prepared manager, function and external Toolsets use declared names unless the caller supplies `fallback`. The declaration caches text by the relevant tool names and reference root. A Host-provided `reference_page` under that root can replace fragments marked `reference=True`; without the page, details remain inline. See [File-backed Operational Guidance](09-context-and-memory.md#file-backed-operational-guidance).

## Root Public Surface

`a13n_harness.__all__` is the code-first root facade for the primary build, bind, run, observe, and continue path. The package exposes these names lazily from their owners; `test_public_api.py` verifies that declared public exports resolve. The owning modules expose the complete typed APIs. `a13n_harness.builder` owns construction, `a13n_harness.execution` owns `ExecutableAgent` and `HarnessRunStream`, and `a13n_harness.live` owns `HarnessLiveStream`. The execution module does not re-export construction APIs. Business-output adaptation is package-private.

A public feature-family API has a stable documented import route through its owning module without becoming part of the root facade. The subsystem contracts describe those routes and the behavior behind them:

- Extension composition starts with `a13n_harness.capabilities`, `a13n_harness.toolsets`, `a13n_harness.tools`, and `a13n_harness.plugins`. See [Agent Build](03-agent-definition-and-build.md), [Plugins](05-plugin-system.md), [Tool Execution](07-tool-execution.md), and [Delegation](11-delegation-and-subagents.md) for composition and Host boundaries.
- Environment execution APIs live under `a13n_harness.environment`. Harness Providers construct execution connectors; Service owns [Environment management](../a13n-service/06a-environment-management.md). Environment execution ships with Harness; [Environment Execution](08a-environment-execution.md#compatibility) defines package and import compatibility.
- Model integration and OAuth have separate owners. See [Input, Model, and Output](16-input-model-and-output.md) and [Model Authentication](16a-model-authentication.md). Native Codex credentials, sources, and ordinary browser login are imported from upstream `pydantic_ai.providers.openai_codex`; Harness exposes its supplemental Codex and Grok flows through the Model authentication feature.
- File and record memory Capabilities compose with stores and Provider definitions in `a13n_harness.providers.memory`. See [File Memory](21-file-memory.md) and [Record Memory](21a-record-memory.md).

## ACP client API

`a13n_harness.acp` owns external ACP session, transport, Environment client, and Host tool-bridge APIs. See [External ACP Sessions](25-acp.md) for authority and compatibility.

## Connector Provider API

`a13n_harness.providers.connector` owns Connector definitions and protocol values, with `COMPOSIO` in `a13n_harness.providers.connector.builtins` and Host selection through `a13n_harness.providers.ProviderCatalog`. Direct Hosts supply vendor configuration, credentials, and external account correlation. [Service Providers](../a13n-service/08-providers.md) adds tenant authority, managed account storage, and dispatch checks around the same native operations.

`discover_connectors()` forwards search and reads one bounded page of application summaries in Provider order. Hosts migrating from tuple discovery request the opaque `next_cursor` only when they need another page. `discover_connector(key)` reads availability and setup schema for one application; Composio reads its toolkit-specific authorization configuration only for detail and setup. Full tool discovery has independent aggregate bounds.

## Build API

`HarnessBuilder.build()` accepts an assembled `AgentDefinition` or an `AgentSpec` with code-first construction inputs. An explicit output type defines the typed executable; passing `output_type=None` selects the schema-based overload and requires `AgentSpec.output_schema`. `AgentSpec.with_updates()` and `AgentDefinition.with_updates()` refine presets through validated top-level replacement. A concrete Model and `AgentSpec.model` are mutually exclusive; the typed gateway Provider factory is the string-model inference seam. Tools and Toolsets enter through native Capabilities. The [Build Contract](03-agent-definition-and-build.md#build-api) owns validation, normalization, and extension selection.

The builder fixes instrumentation across the recursively built executable graph. The default selects bounded Harness policy and Host-configured global providers, an explicit value selects providers for individual signals, and `None` disables Harness Observation. See [Instrumentation Contract](19-observation-model.md#instrumentation-contract).

## Run Bindings

`RunBindings` carries the Host's process-local collaborators. Typed feature bindings supply dependencies to selected Capabilities; a binding does not install a Capability or grant authority by itself. Definition-selected operators are stable against Run overrides, and feature providers remain Host-owned. No live collaborator enters continuation State. [Run Bindings and Agent Context](06-execution-context-and-lifecycle.md#runbindings-and-agentcontext) owns the binding lifecycle.

Environment inputs use explicit Run arguments or an advanced runtime binding. Run execution opens Host-owned sources on first use and supplies mount policy, routing, tools, and context. A mount alias selects one Environment. File references use `EnvironmentFileRef` (`alias`, `path`) in the selected target’s namespace. See [Environment Run Inputs](08-environment-integration.md#run-inputs). The optional `StateStore` handles portable checkpoint references and is inherited by inline children; see [Host State Store](10-snapshot-and-resume.md#host-state-store).

Usage reporters and per-request invocation checks are borrowed, process-local collaborators. The [reporting boundary](12-events-observability-and-usage.md#reporting-boundary) owns acknowledgement and retry; [model invocation checks](12-events-observability-and-usage.md#model-invocation-checks-and-identity) own the bounded authoritative refusal `model_call_check_failed`.

## Executable API

An `ExecutableAgent` is reusable immutable build output. The executable owns no entered resources; their lifetimes belong to the Run or supplying caller. `stream()` creates a single-entry, single-consumer stream, and `run()` consumes that stream and runs [post-run hooks](05-plugin-system.md#post-run-hooks-and-forked-inference) after settlement. Hook exceptions propagate after settlement. `compact()` summarizes a settled checkpoint without continuing the conversation; explicit compaction and continuation follow [Snapshot and Resume](10-snapshot-and-resume.md).

Immediate input and `input_factory` are mutually exclusive; omitting both permits a continuation with no new user input. Deferred resumption is a separate correlation envelope consumed by the first native attempt, not new user content. Native usage configuration and a shared accumulator span the attempts of one Run. See [Run Configuration](06-execution-context-and-lifecycle.md#run-configuration) and [Usage Limits](06-execution-context-and-lifecycle.md#usage-limits-and-native-retries).

`tool_recovery` governs [restored pending tool calls](10-snapshot-and-resume.md#restored-pending-tool-calls). The previous `execute_pending_tools` values `False`, `True`, and `"auto"` correspond to `"never"`, `"always"`, and `"declared"`, respectively. `"declared"` is the default. `a13n_harness.tools.recovery_retryable` declares retryability on a native Tool without wrapping its function or mutating an existing Tool.

## Stream API

Entry restores the selected State identity, prepares the Run context, and binds extensions. Iteration starts execution and delivers public events. A terminal result is delivered only after successful Run cleanup. Early exit closes the Run without manufacturing a result. `cancel()` is idempotent; external consumer-task cancellation still propagates as `asyncio.CancelledError` after cleanup. See [Logical Lifecycle](06-execution-context-and-lifecycle.md#logical-lifecycle) and [Cancellation](06-execution-context-and-lifecycle.md#cancellation).

`result` observes terminal delivery. After shutdown, `outcome` exposes the nearest validated candidate, including when cleanup prevented its delivery. Hosts recovering a suspended candidate preserve its state and deferred requests together and still propagate the original failure or cancellation. `export_state()` returns a detached checkpoint while active, then the shutdown checkpoint if available. `diagnostic_error` is available to trusted in-process Hosts and is excluded from state, results, and events. The [State Boundary](06-execution-context-and-lifecycle.md#state-boundary) and [Result and Cleanup](06-execution-context-and-lifecycle.md#result-and-cleanup) own these distinctions.

Steering accepts input for the current logical Run. Its enqueue identity confirms acceptance; canonical history confirms incorporation. [Immediate Steering](06-execution-context-and-lifecycle.md#immediate-steering) owns preemption, tool settlement, and retention. The Host owns durable command receipts and durable Environment associations.

## Result

`HarnessRunResult` separates status, validated business output, continuation State, usage, deferred requests, bounded failure, and detached message views. Completion requires state and compatible output, which may be `None` if the output contract permits it. Suspension requires state and its correlated deferred requests. Failure requires `SafeFailure` and carries state when available; cancellation carries usage and optional latest state. Failed, cancelled, and suspended results carry no business output. [Deferred Calls](07-tool-execution.md#approval-and-deferred-calls) owns the distinction between model calls and target calls.

Result construction and access detach mutable values. Trusted middleware may replace terminal fields while retaining correlation and message views. `output_or_raise()` preserves a valid `None`; `output_json()` projects only completed output under its declared contract. A JSON projection can fail independently of the native outcome; omission, redaction, and size limits belong to consumers. See [Output Boundary](16-input-model-and-output.md#output-boundary).

## Events

Public events wrap validated Pydantic AI events or Harness extensions, with Thread and Run correlation and a monotonic sequence per stream. The terminal result event observes process-local completion. The Host owns durable publication, replay, and fan-out. See [Events and Usage](12-events-observability-and-usage.md#event-model).

## Errors

`HarnessError` subclasses represent stable caller-facing exceptions. Plugin configuration, import, and factory failures suppress raw chaining that could expose private paths, credentials, or configuration. Environment errors project the Provider's safe code and details and protect native causes. `SafeFailure` carries a bounded terminal code, message, details, and retry hint without a traceback or arbitrary objects.

[Result and Cleanup](06-execution-context-and-lifecycle.md#result-and-cleanup) distinguishes safe terminal failure from propagated setup or trusted-code exceptions. A failure after a valid candidate raises `RunCleanupError` carrying the nearest validated candidate; the candidate is not a delivered completion receipt. [Terminal Failure Attribution](06-execution-context-and-lifecycle.md#terminal-failure-attribution) owns execution and recovery error codes, and [Failure Boundary](12-events-observability-and-usage.md#failure-boundary) owns usage-limit normalization.

## Packaging and Compatibility

The `a13n-harness` distribution imports as `a13n_harness`. The base package includes Pydantic, the full Pydantic AI distribution and the dependencies for common direct-model and realtime integrations, local URL and stdio MCP, the shared EIP execution client, observation and pricing primitives, and the restricted runtime used by CodeAct. The wheel includes the official model catalog and Harness pricing replacement data, loaded on explicit access or default pricing construction. The package declares its dependency bounds in project metadata; see [Dependency Compatibility Lines](../repository-model.md#dependency-compatibility-lines) for release rules.

Importing Harness or Provider metadata loads no plugin or Provider target, initializes no SDK or subprocess, reads no environment variable, external file, or credential, scans no entry point, performs no network request, and configures no global instrumentation. Integrated libraries do not activate providers by their presence: credentials, endpoints, and selection are explicit. The Host owns OpenTelemetry SDK and exporter configuration, including Langfuse or Logfire activation.

Environment Provider definitions ship with Harness. The [execution backend boundary](08b-environment-providers.md#execution-backend-boundary) determines where built-in routes use native Files and Shell adapters or the shared EIP execution implementation. Optional vendor SDK extras support their selected routes without adding a new native execution backend or Service management authority. A missing extra fails with a bounded error when its Provider is opened; an optional Capability checks its own required dependencies when selected. A Host supplies the exact Local Envd executable and owns download and install policy. Additional third-party Providers, hosted adapters, tool policies, and media, document, or Web integrations remain explicit Host composition.

Harness middleware factories register under `a13n_harness.plugins`; Environment Provider manifests register under `a13n_harness.providers.plugins`. Explicit catalog loaders import only selected names into immutable catalogs. An opted-in builder can load its Harness plugin catalog from enabled document entries, but never scans or applies an Environment catalog. A default builder with plugin loading disabled reads only the enable variable for that decision and performs no plugin file, package-metadata, or target access. The Host resolves and constructs selected Environment adapters. Other extensions use direct code-first composition. Registration is not process-global and imports do not auto-enable extensions. See [Plugins](05-plugin-system.md).

The public Python API, Observation registry, Harness State envelope, Provider definitions and Environment state codecs, Pydantic message codec, plugin protocol, and recovery policy evolve independently. Harness follows the repository-selected Pydantic AI compatibility line and uses its public Agent, Capability, Model, Toolset, instrumentation, message, deferred, event, output, and usage contracts.

## Boundaries

| Concern                                                          | Owner          |
| ---------------------------------------------------------------- | -------------- |
| Agent loop and native extension primitives                       | Pydantic AI    |
| Public facade, plugin catalog, and process-local Run             | Harness        |
| Durable Agent definitions, artifact locks, and execution records | Host           |
| Provider and Environment implementation                          | Owning package |

## Trade-offs

### Small Code-first Facade vs. a Universal Schema

A small Python facade preserves native composition and type fidelity. Hosted products own stable schemas and adapters for their persisted definitions.

### Async Execution vs. Sync Construction

Providers perform I/O during asynchronous execution and cleanup. Synchronous construction may perform bounded local file and package-metadata I/O when the Host explicitly enables plugin loading.
