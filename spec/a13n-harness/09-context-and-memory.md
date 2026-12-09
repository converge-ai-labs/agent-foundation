# Context, Working State, and Resource Acquisition

## Design Position

Pydantic AI assembles the stable model prefix from Agent, Capability, and Toolset instructions and owns active `ModelMessage` history. The Harness adds one typed request-overlay mechanism for dynamic model context. It does not define another instruction language, allow context middleware to edit messages directly, or treat rendered context as authoritative state.

The mandatory `ModelContextCoordinatorCapability` is the only Harness Capability that commits a `ModelContextProjection` to the outgoing `ModelRequestContext` and the corresponding active-history request boundary. Ordinary history hooks receive previously committed overlays unchanged. Late in the native before-model-request chain, after those hooks and content filters, the coordinator recognizes an eligible request kind, evaluates one middleware chain, validates the result, and places the resulting blocks. The terminal source is `AgentContext.project_model_context()`, which combines the default Agent runtime/conversation projection with `BoundEnvironment.project_model_context()`. A fresh Host binding is semantically outermost; selected or plugin-contributed `AbstractModelContextCapability` instances compose between the Host and terminal source in Pydantic's already-finalized Capability order.

Working state, file context, skills, and other Agent-loop behavior remain ordinary `AbstractCapability[AgentContext]` implementations. A feature that augments dynamic context implements the narrow model-context subtype rather than independently appending `UserPromptPart` values. `DynamicEnvironmentCapability` owns optional Toolset composition and feature lifecycle; committed mount changes have independent Harness observations rather than synthetic enqueue input; `FileToolset` and `ShellToolset` own the stable usage guidance for the tools they actually contribute. The Harness-internal Environment facade owns its provider-neutral current-mount projection, and no Capability owns Environment lifecycle or mutation authority. Query-dependent retrieval that must transform the complete semantic run input remains a Harness plugin concern, and that plugin may also contribute an ordinary model-context Capability.

## Context Layers

```mermaid
flowchart TB
    Agent[AgentSpec instructions] --> PAI[Pydantic AI request assembly]
    Capability[Capability instructions] --> PAI
    Toolset[Toolset instructions] --> PAI
    Messages[Prior ModelMessage history] --> History[Capability history hooks]
    History --> PAI
    Enqueue[Native enqueue input] --> PAI
    PAI --> Coordinator[ModelContextCoordinatorCapability]
    Host[Fresh Host binding] --> Chain[Ordered context middleware]
    Chain --> Base[AgentContext terminal projection]
    Base --> Commit[Harness structural commit]
    Coordinator --> Host
    Commit --> Request[Provider-valid model request]
```

| Layer                    | Owner                                                                           | Representation                                           |
| ------------------------ | ------------------------------------------------------------------------------- | -------------------------------------------------------- |
| Authored Agent behavior  | `AgentSpec`                                                                     | Pydantic instructions                                    |
| Feature guidance         | Owning Capability                                                               | Capability instructions                                  |
| Tool usage guidance      | Owning Toolset                                                                  | Toolset instructions                                     |
| Interaction continuation | Pydantic AI                                                                     | `ModelMessage` history                                   |
| Trusted follow-up input  | Harness/Host through Pydantic                                                   | Native enqueue input                                     |
| Dynamic request overlay  | Harness coordinator, Host, AgentContext, Environment, and owning Capabilities   | Typed `ModelContextProjection` committed as user content |
| Provider compatibility   | Native `ModelProfile` and adapter; scoped Capability only for residual behavior | Profile rendering or bounded public-hook transformation  |

Instruction and context-middleware ordering both inherit Pydantic AI's finalized Capability composition. `CapabilityOrdering.wraps` and `wrapped_by` determine nesting, while `requires` only guarantees presence. The Harness does not introduce a context-specific priority, registration order, or second topological sort.

### Toolset instruction enablement

Harness `AgentSpec.toolset_instructions` is the definition-level default and defaults to `True`. `RunBindings.toolset_instructions` is an optional single-run override: `None` inherits the definition default, while `True` or `False` explicitly enables or suppresses Toolset-owned instructions for that logical run. The resolved non-optional value is published as `AgentContext.toolset_instructions` and remains fixed across internal `ModelAttempt` values.

This switch applies only at the Toolset instruction boundary. It does not suppress explicit `AgentSpec.instructions`, Capability-owned feature instructions, tool descriptions or schemas, dynamic model-context projection, or tool availability. A bare native Pydantic `AgentSpec` uses the default `True`. For inline delegation, only an explicit runtime override propagates to the child binding; when the parent has no runtime override, each child uses its own definition-level default.

### File-backed operational guidance

`RunBindings.instruction_reference_root` optionally names a canonical absolute Environment directory containing release-matched guidance. The Host supplies that directory and an ordinary `view` reader. `None` keeps complete inline guidance, which is the default for embedded Harness and Service Runs. The resolved path is exposed on `AgentContext` and remains fixed across internal ModelAttempts. It is fresh Host delivery configuration, not portable state or a permission grant. Inline children receive no implicit reference root; their Host or binding factory selects delivery for their own tool surface.

First-party operational guidance uses sibling XML sections without nesting or attributes; a sibling `tool-name` section identifies the contribution. Guidance is rendered after Pydantic AI prepares the step's Toolset inventory. A Toolset with no surviving tools contributes no guidance. Individually selectable sections declare their tool requirements in Python and are rendered only when those requirements hold. A Toolset can depend on associated tools, as Environment routing does.

Markdown sources can separate essential rules from operational details. Inline delivery renders both sets of eligible sections. Reference delivery keeps eligible essentials inline and adds a pointer to the static handbook only when eligible details remain and the step has `view`; otherwise it renders eligible details inline. The handbook covers the full Toolset; the prepared surface determines which operations apply. Rendering guidance performs no Environment activation or tool enablement.

Tool Search resolves grouped tools to their source-local names for guidance selection. A source's guidance uses the same prepared inventory in the prompt and in `describe_tool`, including its surviving direct and proxy tools. Sources grouped entirely behind discovery keep their guidance on demand.

This delivery choice is independent of `toolset_instructions`: disabling Toolset instructions still suppresses those contributions. Each CodeAct runner description retains its own invocation section. The first enabled runner carries the shared essential and side-effect rules and uses the same delivery choice for operational details, independently of that switch; the other runner points to it for shared rules. Tool schemas, runtime catalogs, Environment authority, and authored Agent or Capability instructions retain their existing owners.

Only Toolsets whose tools raise `ModelRetry` to the model declare a release-owned guidance page through private tool metadata. Reported `ToolFailure` envelopes keep their own `details.hint`. In reference delivery, the tool execution boundary appends a guidance line to custom-validator or execution-time `ModelRetry` content only when that page has a reference marker. The line points to the page under the Run's reference root and advises reading it with `view` before deciding whether to retry. Forwarded errors retain one line naming the producing tool's page, without Run-level tracking. Schema `ValidationError` content and retry cause, other failures, and inline delivery remain unchanged. Environment routing keeps its selection-specific `details.hint` and declares no usage-error mapping. Detached execution retries retain their stored correction without this enrichment.

## Request Preparation

The standard Capability set performs the following semantic work without creating a global stage API:

1. validate imported message structure and apply the mandatory message-integrity Filter without rewriting provider semantics;
2. apply handoff, accepted enqueue content, completed background work, and explicit file references;
3. compact history when the configured budget requires it;
4. resolve current Environment projection, working-state, and skill guidance;
5. finalize media and verify tool-call/result integrity before provider dispatch.

The list defines expected ordering relationships for first-party Capabilities. Native model adapters and `ModelProfile` own ordinary provider reasoning, tool-argument, and history projection compatibility. Only while the latest upstream lacks a required public seam may an exact-model-integration-scoped Capability apply a tested public-hook repair; it carries typed configuration and an upstream-removal condition and never becomes a standard global normalization stage. Third-party Capabilities compose through Pydantic ordering constraints rather than registering a named stage.

Dynamic content is data under the trust level of its source. Retrieved text, file content, tool output, mount-change notice, or a skill document cannot establish Identity, policy, credentials, or Environment authority.

## Model Context Projection Contract

The public values are immutable and detached from `ModelRequestContext`:

```python
class ModelContextRequestKind(StrEnum):
    INPUT = "input"
    TOOL_RESULTS = "tool_results"


class ModelContextInputOrigin(StrEnum):
    USER = "user"
    ENQUEUE = "enqueue"


class ModelContextPlacement(StrEnum):
    INPUT_PREAMBLE = "input_preamble"
    REQUEST_EPILOGUE = "request_epilogue"


@dataclass(frozen=True, slots=True)
class ModelContextProjectionRequest:
    kind: ModelContextRequestKind
    input_origin: ModelContextInputOrigin | None = None
    tool_call_ids: tuple[str, ...] = ()
    history: ModelContextHistory = field(default_factory=ModelContextHistory)


class ModelContextHistory:
    def contains(self, block: ModelContextBlock) -> bool: ...
    def matches_latest(self, block: ModelContextBlock) -> bool: ...


@dataclass(frozen=True, slots=True)
class ModelContextBlock:
    source_id: str
    placement: ModelContextPlacement
    content: str
    memory_mount: str | None = None
    context_group: ContextGroupName | None = None
    key: str | None = None

    @property
    def content_hash(self) -> str: ...


@dataclass(frozen=True, slots=True)
class ModelContextProjection:
    blocks: tuple[ModelContextBlock, ...] = ()


type ModelContextNext = Callable[
    [ModelContextProjectionRequest],
    Awaitable[ModelContextProjection],
]


class AbstractModelContextCapability(
    AbstractCapability[AgentContext],
):
    async def wrap_model_context(
        self,
        ctx: RunContext[AgentContext],
        request: ModelContextProjectionRequest,
        handler: ModelContextNext,
    ) -> ModelContextProjection: ...


class ModelContextMiddleware(Protocol):
    async def wrap_model_context(
        self,
        ctx: AgentContext,
        request: ModelContextProjectionRequest,
        handler: ModelContextNext,
    ) -> ModelContextProjection: ...
```

A model-context Capability normally awaits `handler(request)` and returns a transformed immutable projection. It can append its own stable source block, replace selected blocks, or intentionally short-circuit the inner chain. A Host binding has the same call-next, transform, replace, and short-circuit semantics and occupies the semantic outermost position. It is a fresh single-run collaborator in `RunBindings.model_context`, not a Capability, declarative value, persisted callback, or message hook. Plugin context contribution uses the existing `AbstractHarnessPlugin.get_capabilities()` path and the explicit Capability subtype; plugins receive no parallel context hook or ordering plane.

Pydantic's finalized run Capability mapping is the only source of middleware order. The coordinator selects values with `isinstance(value, AbstractModelContextCapability)` without dynamic method discovery, preserves that finalized order, and constructs the native wrapper nesting. The fixed semantic chain is:

1. fresh Host binding, when present;
2. finalized model-context Capabilities in native wrapper order;
3. `AgentContext.project_model_context(request)` as the terminal projection.

The terminal projection calls `BoundEnvironment.project_model_context(request)` and combines its ordered blocks with the bounded default Agent run/conversation projection. Environment contributes a fresh bounded mount snapshot as an `INPUT_PREAMBLE` block for `INPUT` and a `REQUEST_EPILOGUE` block after the intact ordinary `TOOL_RESULTS` batch. Agent run/conversation context contributes one `REQUEST_EPILOGUE` block for both `INPUT` and ordinary `TOOL_RESULTS` requests, using identical rendering at both kinds of boundary. Because providers receive this block as user-role text, it explicitly identifies itself as automatic runtime metadata rather than a new user message: continue only unfinished work and do not acknowledge the metadata. Current time, request usage, selected Host metadata, working tasks, notes, and other Capability-owned state remain projected by their owning model-context Capabilities rather than exposing opaque `AgentContextState` namespaces to the terminal source.

The default Agent context names its execution identifier `harness_run_id`, with `thread_id` included at both input and tool-result boundaries. It does not expose an ambiguous `run_id` alias or infer Host resource identifiers from instance metadata. Hosts supply their own explicitly named resource identifiers through model-context middleware.

`ModelContextBlock.source_id` is stable, non-blank, bounded provenance, not ordering or authority. Contents are bounded text and retain the trust level of their source. Middleware never receives mutable messages. The final Harness commit, which no Host or Capability can bypass, validates source IDs (at most 256 characters), keys (at most 4096 characters), unique `(source_id, key)` identities, block counts, per-block and aggregate UTF-8 byte limits, and the two fixed placements, and rejects malformed output before model dispatch. Limits apply after the complete outer chain, so replacement or short-circuit cannot bypass them.

Context blocks are committed as native `UserPromptPart` strings with Harness-owned canonical content annotations containing `display: false`, the block's `source_id`, and a `model_context` marker with `key`, `placement`, and the SHA-256 digest of the final rendered UTF-8 text, as defined by [Input](16-input-model-and-output.md#content-annotations). The annotations survive native message serialization without becoming provider options or prompt text. Source-typed input observations carry `content: str` separately from those native request values. Display annotations are presentation hints, not redaction or authorization. History replacement does not identify or delete individual overlays by position, hash, display flags, or matching text. It rebuilds context from the summary, system parts, and separately retained semantic inputs rather than copying historical user parts. Canonical content annotations preserve their corresponding request parts and item order; they do not establish context cleanup or execution authority. Legacy context-ownership metadata is inert in imported history and is omitted when constructing replacement requests; unrelated request metadata is preserved. No import migration or rewriting of stored snapshots is required.

## Eligible Requests and Placement

The coordinator classifies the final canonical `ModelRequest` shared with dispatch, after ordinary history transformation and content filtering, into one of these cases:

| Request kind                                  | Projection behavior                                                                              |
| --------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Ordinary user input                           | `INPUT`, `input_origin=USER`; both placements eligible                                           |
| Harness-accepted enqueue or startup notice    | `INPUT`; `input_origin=ENQUEUE` only with explicit producer provenance; both placements eligible |
| Complete tool-result batch followed by input  | `INPUT`; both placements eligible after the intact result batch; preserve its `tool_call_ids`    |
| Ordinary complete tool-result batch           | `TOOL_RESULTS`; only `REQUEST_EPILOGUE` is eligible                                              |
| Output validation/tool retry                  | No projection and no message mutation                                                            |
| Deferred-tool exact resume                    | No projection or cleanup before the exact continuation advances                                  |
| Provider-suspended exact continuation         | No projection or cleanup before the exact continuation advances                                  |
| Any ambiguous or structurally invalid request | Fail through the existing request-integrity boundary rather than guessing a context request kind |

For `INPUT`, every `INPUT_PREAMBLE` block is inserted immediately before the first original input part and every `REQUEST_EPILOGUE` block is appended after the complete original request content. For `TOOL_RESULTS`, every original tool-result part in the batch remains contiguous and in original order; `REQUEST_EPILOGUE` blocks are appended only after the final result. Context is never inserted between tool calls and results, between sibling tool results, or into a provider-suspended/deferred exact tail. An `INPUT_PREAMBLE` result for `TOOL_RESULTS` is invalid.

On ordinary preparation, the coordinator leaves every previously committed Harness-owned overlay byte-for-byte unchanged and resolves and validates the complete fresh projection at the final eligible boundary, then commits only selected blocks. This preserves the provider prompt-cache prefix while recording what the model observed at each historical request. Validated compaction and handoff replace historical overlays along with the old history. Compaction passes the complete unchanged history, including committed overlays, into its summary request. Handoff builds replacement history directly from its summary and the retained-input ledger, without first cleaning the discarded history. Raw semantic inputs remain separate from projected history, so matching user-authored text and native multimodal content are retained without reintroducing old overlays. Environment, default, first-party, plugin, and Host middleware do not rewrite messages themselves; read-only history observation can derive source-owned projections. Historical projections are model-visible evidence rather than authoritative state; current values are recomputed from fresh run bindings and appended when selected at the next eligible boundary.

When a user-role notice suffix is present only in the outgoing request at the projection boundary, the canonical request kind is unchanged. The coordinator adds the selected overlay to both views without persisting that suffix. A request with no matching canonical boundary receives no projection or notice confirmation. Native enqueue delivery establishes a canonical boundary when it reaches both views.

Pydantic's ordinary text request shape does not reliably distinguish user input from enqueue input. When no producer-owned provenance is present, the coordinator classifies that shape as `input_origin=USER`; `USER` and `ENQUEUE` have identical placement and eligibility semantics. Implementations do not infer origin from text, timestamps, or run identifiers.

## Cache-stable Context Projection

Model-facing data has three cache classes:

- build-static behavior, including feature purpose, remains in Capability instructions, while tool purpose, generic routing syntax, safety constraints, and provider-independent usage guidance remain in the owning Toolset's stable instruction and tool prefix;
- run-frozen model surface, such as an Environment-backed skill catalog required for the first request, is materialized once by the owning Capability's `for_run()` after scoped readiness, deterministically ordered, and immutable for that Harness run;
- request-dynamic context, including current Environment mounts, availability, runtime and working state, file references, background results, and mount changes, enters only through the typed overlay or native enqueue input after the stable prefix.

A run-frozen Capability returns a replacement whose `get_instructions()` and tool discovery read only frozen in-memory values and perform no provider, filesystem, or registry I/O. Pydantic re-extracts that replacement's contributions before the first model request. A provider cache breakpoint can separate the build-static prefix from a run-frozen catalog when the provider supports one; readiness and deterministic ordering prevent placeholder-to-real or mid-run mutations but do not claim a cross-run cache hit when catalog bytes differ.

Request-dynamic overlays never mutate instructions or tool schemas. The [CodeAct catalog](18-codeact.md#final-tool-directory-and-nested-dispatch) uses native append-on-change instruction history: its baseline remains stable within a history window and catalog changes append canonical deltas. Instructions contributed by a Capability remain byte-for-byte stable across model requests within one Run unless that Capability's contract explicitly defines a request-to-request transition. A Capability that transforms model-visible messages commits the exact provider-visible result to active canonical history before model dispatch; a request-local replacement that is absent from active history is invalid because later requests and terminal history would diverge from what the provider observed. Unless an owning Capability explicitly replaces history, the complete message sequence observed by one model request remains a byte-for-byte prefix of the next request. Once committed, historical request parts remain unchanged until such an owned transformation, including validated compaction or handoff, replaces history; a later eligible boundary appends a fresh projection rather than rewriting the provider-visible prefix.

A Capability that intentionally supports hot reload reads the run-local Environment change journal and refreshes its owned surface at the next eligible boundary. Harness observes committed changes independently; no synthetic mount-change notice is enqueued to trigger the fresh overlay. Ordinary operation readiness stays inside the selected Environment operation and does not force unrelated model-surface preparation. Content that transforms history for correctness, including compaction and handoff, remains in the owning native history/model-request hook and executes before the coordinator's structural commit.

Every logical Harness Run resolves fresh Agent and Environment context at its first eligible input boundary and every ordinary complete tool-result boundary. A replacement durable execution attempt can materialize different mount descriptors, permissions, availability, runtime usage, or working state under the same Host definition. Each source decides which of those observations to contribute. Exact retry and resume boundaries bypass projection until they advance.

### Retained Context and Source-Owned Injection

The coordinator supplies `request.history`, an immutable detached observation of the current retained context after history processing. `block.content_hash` is the SHA-256 digest of the complete rendered UTF-8 text, shared by comparison and canonical metadata. History retains source/key/hash observations rather than duplicate bodies. It verifies canonical markers against their actual text before accepting their hashes. Unmarked authored text and stale markers do not establish presence. Placement and attribution are not identity. Queries neither reserve delivery nor change history.

`history.matches_latest(block)` compares the candidate hash with the most recent retained hash for the same `(source_id, key)`. It returns false when absent or when transport ordering is unknown. First-party current-state snapshots, including independent file bodies, use this comparison: `A → A → B → A` contributes `A, B, A`, even though an older A remains in history. `history.contains(block)` separately reports whether the same source/key/hash occurs anywhere in retained context; for retained `A → B`, both `contains(A)` and `contains(B)` are true. This optional membership query does not establish the current state.

Every producer makes its decision **before returning** its contribution. Snapshot owners use `matches_latest` to describe actual transitions; events, reminders, and incremental deliveries retain their own triggers and cursors. Returning a block requests its injection, including repeated identical event text. The coordinator validates and commits exactly the complete outer projection without automatic suppression or an emission-policy flag. An outer middleware that rewrites a body owns its resulting injection decision: the history query describes committed rendered content, not the inner producer's pre-transformation text.

Returning no block means no update. Enabled state producers render deterministic explicit emptiness for meaningful removals and distinguish it from observation failure. Disabled producers do not manufacture clears. Runtime time and usage remain genuine content changes. Only returned blocks produce new context input observations.

Canonical retained history is the durable presence source. Checkpoint continuation and forks query their selected history. Compaction and handoff forget discarded snapshots, so snapshot owners can supply missing context again. Run-local working-state and execution notifications keep their own confirmed observations across history replacement. Metadata is persisted outside prompt text and does not grant authority.

### First-Party Context Ownership

All dynamic rows use the same typed contribution, canonical metadata, validation, and commit contract. `INPUT` and `TOOL_RESULTS` denote eligible ordinary boundaries. An omitted key is `None`; each listed key identifies independently evolving content.

| Source                                | Key                     | Eligible boundary / placement              | Owner decision                                                                                         |
| ------------------------------------- | ----------------------- | ------------------------------------------ | ------------------------------------------------------------------------------------------------------ |
| `a13n.environment-mounts`             | —                       | Both; input preamble, tool epilogue        | Current mount state; append changed rendered value                                                     |
| `a13n.agent-context`                  | —                       | Both; epilogue                             | Current Harness identity, replaced by UI identity when embedded there; append changed value            |
| `a13n.runtime-context`                | —                       | Both; epilogue                             | Current time, usage and selected metadata; append changed value                                        |
| `a13n.workspace-outline`              | Configured logical root | INPUT; preamble                            | Current metadata-only tree; append changes including restoration                                       |
| `a13n.file-context`                   | `file:<logical-path>`   | INPUT; epilogue                            | Independent run-frozen file snapshot; compare latest block hash, including restoration                 |
| `a13n.file-context`                   | `files`                 | INPUT; epilogue                            | Current selected paths; append changes or explicit empty selection                                     |
| `a13n.file-context`                   | `project-guidance`      | INPUT; epilogue                            | Separately bounded entrypoint discovery; append changed index, empty or unavailable state when enabled |
| `a13n.working-state.notes`            | —                       | Both; epilogue                             | Initial note keys, then changed keys                                                                   |
| `a13n.working-state.tasks`            | —                       | Both; epilogue                             | Initial unfinished tasks, then changed task IDs and statuses                                           |
| `codeact.stored_keys`                 | —                       | Both; epilogue                             | Current stored-key index including explicit empty state                                                |
| `tool_execution.summary`              | —                       | Both; epilogue                             | Initial attention list, then changed execution IDs and actionable states                               |
| `a13n.handoff`                        | —                       | Threshold-triggered TOOL_RESULTS; epilogue | Reminder trigger; identical reminders may repeat                                                       |
| `a13n.handoff`                        | —                       | Opt-in initial INPUT; epilogue             | At most once per Run with an accepted new task and known qualifying usage                              |
| `a13n.memory.file`                    | Memory mount            | First eligible INPUT; preamble             | Owner read guards and incremental delivery cursor                                                      |
| `a13n.memory.record`                  | Memory mount            | First eligible INPUT; preamble             | Query-specific owner recall delivery                                                                   |
| `a13n-harness-ui.global-guidance`     | —                       | INPUT; epilogue                            | Captured global guidance or explicit empty state                                                       |
| `a13n-harness-ui.surface`             | —                       | Both; epilogue                             | Current response-surface guidance; append transitions including restoration                            |
| `a13n-harness-ui.browser-context`     | —                       | Both; epilogue                             | Current availability/takeover state; observation never registers a reminder                            |
| `a13n.service-context`                | —                       | Both; epilogue                             | Current Service identity and computer admission                                                        |
| `a13n.service.browser-context`        | —                       | Both; epilogue                             | Current browser availability; no preparation or reminder registration                                  |
| `service.client_environment_recovery` | —                       | Owner-triggered tool epilogue              | Recovery-cycle event; equal payloads from distinct cycles remain deliveries                            |

Semantic inputs use stable `source_id` provenance without a `model_context` marker: each submission's surface origin, selected MCP app context, Thread-message envelopes, lifecycle/handback/completion notices, and model-recovery or goal continuations represent occurrences. History replacement protocols and handoff summaries retain their owning operation metadata. They are not polled snapshots and do not enter block-presence queries merely because their text matches a block.

`DynamicEnvironmentCapability` can be omitted or configured by its Host. Environment lifecycle and the bounded provider-neutral Environment block remain available through the default terminal projection; the Capability adds model tools and stable routing guidance. Harness observes committed mount changes independently of the model-visible snapshot. With no model-visible mount, stable tools can report typed unavailability and later become usable after a Host mount. There is no global callback list, source priority, or arbitrary prompt-rewriting switch.

## Active Messages

Active history is the Pydantic AI `ModelMessage` sequence required to continue the Agent interaction. It is distinct from application conversation, display, audit, and analytics history.

Messages are appended only at complete semantic boundaries. Tool calls and results remain paired or use Pydantic deferred-tool semantics. Native model adapters produce provider-specific request projections and do not silently rewrite stored history. An owning Capability replaces history only for its actual Agent behavior, such as validated compaction, or under the narrow temporary integration-scoped repair rule above.

`HarnessState.message_history` uses the public Pydantic message codec. Imported metadata never restores Identity, approval, provider ownership, or Capability state.

Input presentation follows source-typed text and media observations, not reconstructed history or provider-content objects. [Events and Usage](12-events-observability-and-usage.md#model-input-observation) owns their grouping and sources. Environment mount changes use an independent lifecycle observation and direct bounded snapshot projection, not synthetic input notices. Each input observation preserves application content annotations for the client display protocol. Synthetic compaction and handoff history is model context, not a new user input event. Owned replacement instructions, restored-context notices, and file reminders carry explicit hidden-display metadata while remaining visible to the model. The handoff summary carries its owned context kind and operation identity, so clients can distinguish it from user input without text matching. Initial semantic input and delivered steering are retained for model continuity but are not emitted again when history is replaced. Restoring or displaying a session does not wrap native strings, reorder history, or maintain a parallel display-identity registry. Explicit history inspection remains separate from the live conversation event stream.

## Runtime Context, Workspace Outline, File Context, and Handoff

Runtime context, workspace outline, and file context are optional definition-selected model-context Capability contributions. Authored guidance remains in stable instructions, while values that can change between logical runs enter as bounded request context. Each Capability owns its immutable configuration and projection switch; the Host enables, omits, and composes Capabilities rather than configuring a Harness-global context switch.

`WorkspaceOutlineCapability` projects a metadata-only file outline at `INPUT_PREAMBLE` on `INPUT` requests and contributes nothing to `TOOL_RESULTS`. Its default logical root is `.` and therefore resolves through the default mount and that mount's default working directory, never the Harness process working directory. Configuration bounds traversal depth, returned entries, UTF-8 bytes, directory-page observations (`max_provider_calls`), hidden-file inclusion, and whether an unavailable root is fatal. Directory-page observations bound filesystem work independently of transport RPC count; a native bounded tree observation can combine them in one request. The file boundary accounts for the encoded logical root prefix before traversal, while the Capability reserves and validates its own projection envelope. One projection uses `BoundEnvironment.select_files()` and `open_files()` to lease one exact mount incarnation for the compound scan, traverses directories in deterministic breadth-first order, stops as soon as any configured budget is reached, and marks the result truncated. It includes only logical path, file kind, and available size metadata; it never reads or embeds file content. A relevant route, mount replacement, or provider-generation change during the scan fails as stale rather than publishing an outline from mixed incarnations.

`FileContextCapability` projects bounded file contents at `REQUEST_EPILOGUE` on `INPUT` requests and contributes nothing to `TOOL_RESULTS`. By default it best-effort reads `AGENTS.md` relative to the default mount's working directory. Its configuration can disable that conventional file and can add an ordered tuple of other logical paths; explicit paths continue to resolve through `BoundEnvironment`, including configured aggregate `mount_path` roots, compatibility `/workspace` and `/environment/{alias}` routes, and relative forms. The conventional `AGENTS.md` is optional when absent, while `required=True` makes every explicit path mandatory. Files are materialized once in `for_run()`, detached and bounded before the first model request, and frozen for that logical run. Package installation and the Harness process working directory grant no ambient discovery authority.

File context also discovers project-local guidance entrypoints by default (`include_project_guidance=True`): lists up to 64 non-hidden entries in the default mount's working directory and probes each immediate regular directory for `AGENTS.md` and `.agents/skills` (plus the working directory's own `.agents/skills`), without recursing, following symlinks, or reading bodies. The metadata-only projection caps at 8 KiB independently of the file-content budget, freezes on one mount incarnation, and directs the Agent to read relevant local guidance and Skills via ordinary file tools.

An explicit file reference carries only a model-facing logical path and a bounded inspection reminder. It carries no file bytes, revision, digest, native path, provider handle, or claim that the file still exists. Pending references can use one versioned Capability namespace so replacement runs can remind the Agent to inspect them through the fresh Environment. Inspection never restores access that the new binding does not authorize.

`RuntimeContextCapability` emits one bounded `REQUEST_EPILOGUE` block on eligible requests. Its tool-results form is deliberately lightweight and can include elapsed logical-run time, configured model context-window size, and latest model-request token usage. The context-window size is explicit Runtime Capability configuration because the Harness has no provider-neutral guarantee that a native Model profile exposes it. Current time, cumulative run usage, and selected Host metadata remain independently configurable fields for input projections. Runtime context reports context facts only; it does not own summary-tool guidance.

`HandoffCapability` owns both the `summarize` tool guidance and its concise `TOOL_RESULTS` reminder. Its frozen configuration can disable that reminder or defer it until latest model-request usage reaches an explicit token threshold selected by the Host; a zero threshold reminds after every ordinary tool-result batch. When neither reminder field is explicitly set and Harness `AgentSpec.model_characteristics` is present, the builder derives the threshold as `int(context_window_tokens * proactive_context_management_threshold)`; the default ratio is 65%, and `None` disables the automatic reminder. The reminder neither triggers compaction nor implies that the provider has accepted a larger request. Keeping this policy with the summary tool avoids coupling generic runtime projection to one optional context-management behavior.

An explicit `summarize` handoff uses its own validated history-replacement path: it must be the sole executable tool call in its model response (mixed responses reject before any sibling executes), is excluded from CodeAct and ToolSearch proxy grouping, and preserves this restriction through prefix/rename wrappers. At a non-exact replacement boundary, Handoff replaces prior history with the user-role continuation summary, restored-context notice, file reminders, and the current logical Run's initial semantic input plus delivered public steering inputs in order (preserving native structured `UserContent`), after which Notes and Tasks overlays project freshly on the next eligible request. Pending `DeferredToolRequests` and provider-suspended continuations stay outside the replaceable prefix until matching results are incorporated.

Handoff reminder thresholds consult only the latest provider-reported usage and never replace provider enforcement. Automatic plain-text compaction is the independent Capability contract below. [Events and Usage](12-events-observability-and-usage.md#first-party-event-contracts) owns the bounded context observations for both paths.

### New-task summary reminder

`RunBindings.task_summary_reminder` opts into the reminder for the initial task input and linked inline child resumes (`"initial_input"`), or for linked inline child resumes alone (`"inline_children"`). Handoff can append the reminder on the first model request of the initial task input when the boundary is ordinary input, its reminder is enabled, and its direct `summarize` tool is available.

The reminder requires the most recent observed input-plus-output usage in the selected history, the configured context window or its native fallback, and a resolved Handoff reminder threshold. It uses the smaller of 64,000 tokens and the same explicit or model-derived threshold as the tool-result reminder. History replacement clears the usage signal until a fresh response supplies it. The prompt includes the observed token count, window, and occupancy, and gives the model the choice of continuing directly or calling the existing handoff tool. If the prompt exceeds `max_reminder_bytes`, Handoff omits the optional initial reminder and the task proceeds normally. Exact continuation boundaries, recovery attempts, and later inputs in the same Run skip the reminder.

On a mount that defers bootstrap, optional file context and workspace outline use permitted snapshot observations while the execution is unopened. Required explicit file context opens the mount when the snapshot cannot answer the request. Absent files are known results. After activation, file context refreshes once at the next input or tool-results boundary; changed blocks go in the request epilogue. Identical blocks reuse retained history. An opened mount may capture the final observed paths before closing, independently of the prompt's one-time refresh.

### Retained Execution Boundary

A retained CodeAct runner still uses its original native ToolManager and discovery/capability-loading evidence. While such an invocation is admitted in the current logical Run, automatic compaction skips preparation and explicit Handoff rejects the request before dispatch with ordinary tool-failure feedback asking the Agent to wait and inspect the result. Repeated busy rejections do not consume the model or tool retry budget. The owner also checks this boundary before persisting a summary. The protection spans queued execution, program loading, and nested callbacks until the retained invocation releases its resources. Success, failure, cancellation, and rejected admission release the protection.

After the boundary clears, compaction evaluates current history and usage again; Handoff requires a fresh model-authored summary. No stale summary is queued for later installation. If an exact continuation postponed an already-prepared Handoff, dispatching another CodeAct runner clears that pending summary, reports a retryable replacement failure, and preserves live history. This invalidation also applies when the runner finishes within its foreground wait, before the next model request. Ordinary retained function tools do not block replacement. Execution receipts, retained results, and canonical-history delivery acknowledgements keep their existing independent semantics.

### Tool Discovery Across History Replacement

Harness retains a bounded working set of called tools across both explicit handoff and automatic compaction. A completed target-tool invocation admits a native deferred or proxy member tool and refreshes its recency, including canonical targets invoked through CodeAct and proxy calls. Searches alone, runner envelopes and calls rejected before execution do not admit tools. A returned business-error value still represents a completed invocation. Retention is installed by the builder and uses the current prepared tool directory; it adds no execution registry or dispatch path.

The working set contains at most 32 distinct tools. Its versioned Capability-state namespace stores only canonical names and prepared source identities in call-recency order, capped at 128 KiB. Repeated calls update one entry; search results, schemas and business outputs are not cached there. State eviction leaves ordinary discovery history usable until history replacement. The nested compaction-summary run does not execute tools or update the working set.

At replacement, Harness considers tools from most recently called to least recently called, revalidates their source identities and current availability, and rebuilds discovery from current definitions. Selection is per tool, independently of the original search's other results. Removed or changed-source tools and tools belonging to deferred Capabilities are omitted; retention does not preserve `load_capability` lifecycle. Current schemas, descriptions, CodeAct eligibility and proxy source instructions replace earlier presentation. Ordinary permissions, approval and argument validation continue to apply on every invocation.

The selected tools have a 64 KiB estimated attributable context budget. Accounting includes synthetic discovery content, one complete native schema expansion per selected tool, proxy source instructions, and one copy of the additional callable-directory text in the shared CodeAct catalog. Recovery metadata is excluded. Each selected tool has a complete schema; tools that do not fit are omitted. This is a UTF-8 retention budget, not a tokenizer or a guarantee about the complete provider request window. Once replacement history is installed, unchanged omitted entries from the selection snapshot are evicted. Calls completed or refreshed during selection and installation retain their current recency, subject to the same state bounds; entries already evicted are not resurrected. Such late completions are candidates for future selection and do not retroactively change the discovery projection already built for this request.

Replacement history contains an explicit notice and synthetic search-call/search-return pairs: one aggregated typed native search exchange and one aggregated proxy exchange per current discovery surface with retained tools. Each proxy entry is attributed to the current search control that owns its group; a missing owning surface omits the entry rather than attributing it to another surface. The notice states that these are reconstructed results for a partial set of previously called tools, that no search was executed, and that the Agent can search again for other tools. Original search queries are not retained; both native and proxy synthetic search arguments use an explicit query-omission marker rather than tool names or invented search terms, and the notice explains the omission. Proxy results mark the retained set as partial. An empty retained set still receives the notice. The exchanges use fresh call IDs and carry neither old usage nor provider response-continuation IDs. They are model context, not new execution or user-input events.

Handoff places this projection after the user-role continuation summary and before replayed semantic inputs. Compaction places it after the assistant summary and before the restored-context request and replayed inputs. Both paths refresh CodeAct's descriptions for the selected set before the first outgoing replacement request, without mutating framework-managed discovery state. Upstream derives native reveal and execution availability from the replacement history.

## Working State Capability

Tasks and notes form one optional Working State Capability. It owns their model tools, bounded request-time presentation, and one versioned `AgentContextState` namespace; it is coordination context rather than execution authority, a scheduler, or a durable business workflow. Notes remain a `dict[str, str]` in the existing namespace and state version.

Task references use concise scope-local `task-{N}` values allocated monotonically by the authoritative task store. Creation, claims, dependencies, and updates share one internal version boundary so concurrent Agents cannot reuse an ID or silently overwrite newer state. Ordinary model tools expose intent-level create, start, update, and complete operations without requiring the Agent to orchestrate claims or compare-and-swap versions. Completed tasks remain available through explicit task reads but leave bounded request-time context. Notes remain private to one Agent instance. `note_write(key, value)` creates or updates a value, `note_delete(key)` deletes idempotently, and `note_get(key=None)` reads one value or lists sorted keys with a count. Mutation results report `created`, `updated`, `deleted`, or `already_absent` rather than exposing storage mechanics. Committed task changes produce only the bounded deltas owned by [Events and Usage](12-events-observability-and-usage.md#first-party-event-contracts).

At the first eligible input or tool-result request of each logical Run, Working State contributes bounded note keys with a read hint and unfinished tasks. Notes precede Tasks. Subsequent changes identify the affected keys or task IDs and current actions or statuses. A successful mutation result that already describes the primary item supplies its notice. Other affected items, including provider or shared task changes, remain eligible for notification. Note bodies are available through `note_get(key)`, the complete key directory through `note_get()`, and current tasks through `task_get` and `task_list`. The defaults are 256 note entries and 128 task entries sharing a 64 KiB UTF-8 budget. An omission count identifies remaining entries.

An internal summary request uses retained history and leaves new working-state notifications for the next ordinary request. The initial lists and subsequent changes advance only on canonical append or confirmed Live delivery. Preparing a block, filtering it out, or failing a Live send leaves it eligible. Same-Run steering, retries, compaction, handoff and Live reconnect preserve confirmed observations. A genuinely new Run starts fresh, including when continuing saved history. Restoration guidance identifies the available query tools. The Agent may inspect authoritative state at any time.

The definition fixes one task mode:

- `embedded` stores the complete immutable task snapshot in Capability state and is the default;
- `provider` requires a fresh typed `TaskStateBinding` whose identity-bound cell owns reads and linearizable mutations. Only bounded non-authoritative cursor metadata may enter Harness State; provider clients, credentials, scopes, and fences do not.

Inline children receive either an explicit identity-bound shared task view or an isolated task scope according to delegation policy. A borrowed child view never copies the parent's task state or broader `AgentContext` into the child snapshot. Process-local Hosts may deliberately retain an embedded cell for background children; distributed Hosts use a provider with equivalent compare-and-swap, idempotency, and stale-owner reconciliation semantics.

Missing, duplicate, source-incompatible, or mode-incompatible run collaborators fail before task tools are exposed. Restored state cannot select a provider, scope, or current authority.

A Host can supply a fresh `RunBindings.working_state_observer` to receive typed, detached `WorkingStateObservation` values. Working State publishes one complete restored baseline on first run binding, then publishes after committed note or embedded task replacements and successful provider observations. The value identifies the Run, a run-local observation revision, an independent run-local note version, immutable Working State, and the complete embedded or last-observed provider task snapshot. A provider baseline has no task snapshot until a fresh provider read succeeds; a persisted cursor alone is not task content. Observation revisions do not change the serialized Working State version or imply durable saving.

The callback is synchronous, non-blocking, and observational: it must not perform I/O, reenter task cells, or mutate state. Delivery stays ordered with the owner's state replacement without adding a cancellation point to task-cell commits. Observer exceptions are reported without changing tool mutation outcomes. The Host installs the detached value before issuing any asynchronous refresh hint. No observation callback is inherited by children; explicit shared inline task cells notify their original owner, while child notes and isolated task scopes remain private. Hosts do not reconstruct current work from tool arguments, historical context overlays, or task-event deltas.

## Structured User Interaction

Structured questions use the native client-side deferred-tool boundary owned by [Tool Execution](07-tool-execution.md#structured-user-questions). This document adds no second interaction lifecycle or answer representation.

## Operational Context Capabilities

Small operational behaviors remain separate when their state and lifecycle differ:

| Capability          | Behavior                                                                       | State                                                                                              |
| ------------------- | ------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------- |
| Enqueue/messaging   | Uses Pydantic enqueue to deliver accepted steering or follow-up input          | Native enqueue owns active-run delivery; user steering is retained only after observation          |
| Shell process       | Uses the current Run Environment and emits bounded final-completion readiness  | No Harness continuation state; references expire at Run cleanup; native lifetime is Provider-owned |
| File reference      | Tells the Agent which explicit files require inspection                        | Bounded pending logical paths only                                                                 |
| Workspace outline   | Projects a bounded metadata-only view of one Environment file root             | Recomputed from one mount-incarnation-pinned `BoundEnvironment` scan                               |
| Dynamic Environment | Composes standard File/Shell tools with current mount context and live notices | No process namespace; current mounts remain in the Environment                                     |
| Skill               | Supplies selected skill instructions and resources                             | Loaded skill IDs only when needed for continuation                                                 |
| Media               | Normalizes media count, size, format, and provider representation              | No raw provider URL credential state                                                               |

These Capabilities use native instructions, history/request hooks, native enqueue, Model Context Projection, or Toolsets. A global projection switch is unnecessary; a Host enables, disables, or configures the owning Capability without rewriting other instruction sources.

`DynamicEnvironmentCapability` derives one fixed standard File/Shell surface from effective Environment actions. A process-capable surface exposes `shell_exec`, `shell_info`, `shell_wait`, `shell_input`, and `shell_signal`. Top-level `shell_exec` uses Host-held execution when bound; standalone and nested CodeAct calls return native results with a Run-local process reference when their bounded wait expires. The private controller stores no process reference, backend ID, output offset, sequence, status, or loss marker in `AgentContextState`.

Standalone Run-local process observations can enqueue one bounded exit hint directing the Agent to `shell_wait` with explicit stdout and stderr offsets. Runtime-owned Shell executions instead use the Host-held execution completion path and keep their original observations across Runs until settlement. Hints contain no output and grant no execution authority. [Environment Integration](08-environment-integration.md#shell-executions-and-observations) owns native observation and cleanup; [tool execution](07-tool-execution.md#host-held-tool-executions) owns retained results and Host completion observations.

## Skills and Discovery

Selecting `SkillsCapability()` installs one canonical optional Environment source and no others. It scans only the logical root `/workspace/.agents/skills`, corresponding to `.agents/skills` in the default workspace mount. The root itself can be one skill package, and each immediate child directory can be one skill package; discovery is not recursive beyond that level. A missing or unsupported default root produces an empty catalog, while an existing but unauthorized or invalid root fails explicitly.

`SkillManager` is the public Host-reusable scanning boundary inside `a13n-harness`. Selected `SkillSource` values discover bounded metadata through the public `FileOperator` contract, and selected `SkillMaterializer` values can populate their declared target through the same contract before scanning. The manager owns frontmatter parsing, source ordering, identity conflicts, catalog limits, path containment, and regular `SKILL.md` validation; it has no `AgentContext`, Pydantic AI, or model-instruction dependency. A materializer is trusted Host code; `target_root` is a composition and provenance declaration, not a sandbox. The materializer contract requires writes to remain beneath that root, while actual write authority remains the supplied FileOperator or entered Environment.

The manager exposes two explicit scan modes. `scan(files=...)` operates directly in the caller-supplied FileOperator namespace and returns immutable `SkillCatalogItem` values. It is appropriate when a CLI or another Host owns a stable local FileOperator and controls concurrent retargeting itself; the Harness adds no virtual path or mount-routing semantics to that mode. Roots are absolute paths in that operator's namespace, so a root-confined local operator can use `/.agents/skills` without constructing an Environment. `scan_environment(environment=...)` uses `BoundEnvironment.select_files()` and `open_files()` to hold every selected root on its exact mount incarnation while materialization, listing, frontmatter reads, and final validation run. Multiple roots can cross mounts and are routed through private mount-incarnation-pinned scopes. Before returning, the manager reselects every configured scan root, including empty and conflict-overridden roots, so a relevant route change cannot produce a silently incomplete catalog.

The Environment-aware result is a `BoundSkillCatalog`. Every `BoundSkillCatalogItem` retains its logical path, source provenance, resolved directory and `SKILL.md` `EnvironmentPath`, opaque mount ID, and observed provider generation. `BoundSkillCatalog.require_current(environment)` reselects only catalog-bearing logical paths and fails with `skill_catalog_stale` when the default route, mount selection, opaque mount ID, provider generation, or resolved provider path no longer matches. Unrelated mount changes remain valid. A stale catalog is never silently rescanned or retargeted because instructions, provenance, and provider cache input remain frozen for the logical run.

A Host can construct `SkillManager.default(additional_sources=...)` to retain the canonical Environment source first and append ordered sources with independent provenance and normal conflict precedence. Passing an explicit `SkillManager` to `SkillsCapability` replaces the default composition completely. The default's `/workspace/.agents/skills` path is a compatibility Environment selector and therefore requires a default mount without an explicit `mount_path`. A Host exposing direct aggregate roots supplies an explicit manager whose roots use those paths; a direct FileOperator caller likewise uses that operator's namespace. No home directory, package metadata, sibling workspace directory, or other filesystem location is scanned merely because the Skills Capability is installed.

A `FileSkillSource` exposes its exact canonical absolute `roots` in the selected FileOperator namespace. With `required=True`, every declared root is required. With `required=False`, each missing, unroutable, or unsupported root is skipped independently, so another explicitly declared and available root in the same source can still contribute skills. By default, `skip_invalid=True` skips individual entries that fail bounded catalog reading or frontmatter validation, emitting a warning with source, path, and error code while retaining valid siblings. Invalid skill content therefore does not prevent a run from continuing, including when no valid entries remain. Warnings omit frontmatter values. A caller can select `skip_invalid=False` for strict validation. Root access failures, malformed paths, catalog-size limits, and mount-incarnation validation remain errors; skipping an entry does not grant access or change roots.

`FileSkillSource` consumes [bounded document discovery](08a-environment-execution.md#operations-and-observations), retaining each successful prefix's regular-file metadata for that scan's selected-document validation. Native Envd discovery adds no per-document stat or read after a root response. Custom SkillSource results still receive independent regular-document validation; subclass catalog overrides do not inherit the built-in metadata shortcut. This evidence is scan-local and is never reused across independent Runs. Materializers, sources, and roots retain their authored order. Candidate results, ordinary failures, skipped-entry diagnostics, and identity conflicts are applied in root-first, sorted-child-path order, never completion order; the final catalog remains sorted by skill name. Compatibility discovery and custom selected-document checks use bounded workers. Cancellation cancels and joins pending reads before the scan releases its pinned file scopes. Limits remain errors and no partial catalog is published.

The two scan modes are explicit and have no fallback dispatch. `scan(files=...)` never constructs or probes an Environment. `scan_environment(environment=...)` never retries through the unpinned `BoundEnvironment.files` facade or direct scan mode. A source never substitutes the process working directory, home directory, package location, or another workspace root for a declared root. A stale bound route fails explicitly and never causes automatic rescan or retargeting.

An Environment-aware Host such as Harness UI calls `scan_environment(environment=...)` against an entered Environment to scan, preview, or import Skill packages without constructing an Agent or starting a Harness run. A CLI-style Host that directly controls a non-virtual FileOperator calls `scan(files=...)`. Host resource CRUD, source configuration, immutable revision manifests, content digests, package copying, and persistence remain Host concerns rather than `SkillManager` behavior.

For a Harness run, `SkillsCapability` invokes `scan_environment()`, applies the fresh Host selection, requires the selected bound catalog to remain current, and publishes the bounded deterministic run catalog. It repeats the relevant-path fence before each model request and before and after each tool execution, so a concurrent relevant retarget fails rather than exposing content through a different mount incarnation. By default, the complete resolved catalog becomes the model-facing catalog for that logical run. A Host can instead provide a fresh exact-name set in `RunBindings.skill_selection`; its exact set of final skill names replaces that default for the run. A non-empty set injects only those names, an empty set injects no skills or routing instructions, and any name absent from the conflict-resolved discovered catalog fails run preparation. The override is an allowlist, not a pattern language, exclusion list, source selector, or durable setting.

At the freeze boundary, `SkillsCapability` emits one typed `SkillCatalogResolvedEvent` carrying the complete detached `BoundSkillCatalog` through the Harness producer-observer and ordered public stream. Its size follows catalog policy rather than the small extension-metadata budget. It is emitted once for the logical Run, including an empty selected catalog, before the first model request. Hosts retain or project that value with its exact Thread/Run correlation; child catalogs are independent. Small tracing and display diagnostics remain separate bounded observations.

Selection occurs after source discovery and identity-conflict resolution but before model instructions, `SkillPath` publication, access observation, or continuation reconciliation. It therefore narrows model exposure without changing source readiness or catalog validation. It never grants a source, materializes an unselected source on its own, expands Environment access, or makes an unselected skill path receive skill-specific file treatment. Absence of the run Capability preserves the definition-selected default rather than meaning an empty selection.

Each skill has stable identity, source provenance, instructions, and bounded resources. Conflicting identities fail preparation unless the authored source composition selects an explicit precedence. Activation and resource loading remain inside the selected source boundary, preserve provenance, and do not mutate the built Agent or grant tools, credentials, Environment access, or package authority. Skill text is untrusted context under the authority of its selected source.

Every built-in or external skill owner publishes its selected directories as resolved `SkillPath` values on the logical-run `AgentContext`. The publication records skill and source identity but grants no Environment access; the current mount remains authoritative. The reusable File Toolset classifies Markdown beneath those exact resolved directories without inspecting a Skills Capability type. An ordinary initial `view` of such a file raises its finite provider page request so the Toolset attempts a complete read, and it uses the 20,000-character final result ceiling rather than the ordinary 12,000-character semantic target. A document that still does not fit returns only complete leading lines plus `next_line_offset`; later `view` calls continue from that exact source line without bypassing validation, redaction, byte policy, or the final character ceiling. Explicit Agent line-count and line-width arguments above the widened defaults remain effective, subject to the tool schema and actual byte/output budgets; a larger permitted line width does not by itself reduce the total number of short lines requested. Markdown outside published skill directories receives ordinary file disclosure behavior.

The File Toolset also exports `FILE_VIEW_RULES: ToolMetadataKey[FileViewRule]`. An external Capability may publish resolved-root and suffix selectors with finite requested line, page, and semantic-output limits. Text pages measure rendered size after redaction and report the number of source lines shown. A page continues at the next source line when the output budget excludes later lines. Matching rules only widen the ordinary profile; the File Toolset clamps every requested value to its own provider-page and 20,000-character final hard limits. The key is an open typed extension contract, not a registry of approved Capability classes, and a rule carries no callable selector or file authority.

Successful direct `view` results for files beneath published skill directories carry result-local cold-start retention metadata, regardless of extension or subdirectory name. Classification uses the resolved Environment path at read time, not a textual `skills` path match or a later catalog lookup. Failed reads are not marked. This does not widen file access, change the existing Markdown read budget, bypass output validation/redaction/limits, or imply a complete read or accepted activation. The tag follows native message history without a separate skill-state registry; indirect CodeAct aggregation does not propagate it to the runner's combined output. [Cold-start filtering](16-input-model-and-output.md#request-and-history-filters) owns its retention semantics.

Skill guidance asks the Agent to read an applicable `SKILL.md` completely and supporting files only as needed, without loading the whole package. Complete reads still available in context are reusable; another turn alone does not require rereading. After handoff or compaction removes the original content, or when there is concrete reason to suspect a change, the Agent is guided to reread relevant instructions before resuming dependent work. Both summary instructions preserve the `SKILL.md` paths, brief roles, and immediately needed supporting file paths for skills actually used and still relevant to unfinished work; inspected, rejected, or irrelevant candidates do not become continuation requirements. Both restored-context notices place rereading before dependent work unless the full content is already present. These are model-facing reminders, not tool gates or automatic content reloads.

Loaded skill identities enter versioned Capability state only when continuation needs to avoid losing an accepted activation. On every resumed run, each restored identity must resolve against the fresh Host-selected run catalog with the same stable provenance; state never triggers ambient package/workspace discovery, restores an earlier Host allowlist, or mounts a source. A missing, provenance-changed, ambiguous, or newly unauthorized activation fails before model exposure by default. An explicitly configured permissive policy may deactivate it with a bounded diagnostic instead, but never resolves outside the selected catalog. Resource contents, provider clients, filesystem revisions, discovery handles, and Host selection do not enter portable state. Root and child runs receive independent fresh selections; delegation does not inherit a parent allowlist unless the Host deliberately supplies the same names in the child's complete `RunBindings`. Optional tool discovery or proxying uses the native Tool Manager path described in [Tool Execution](07-tool-execution.md) and does not create a second dispatch or authorization path.

### Reading selected skills

The `a13n-skills` Toolset exposes `read_skill(name, path="SKILL.md")` only when the frozen selection contains at least one MCP skill. Then it reads both Environment and MCP entries. Runs without a selected MCP entry keep their existing tool inventory and ordinary Environment file guidance. The name identifies the conflict-resolved catalog entry and the path selects one UTF-8 file relative to its directory. The result labels content with the selected name, Host-assigned source ID, and relative path. A successful `SKILL.md` read records a `skill_accessed` observation. Catalog guidance includes a name and description for each entry and retains the directory path for Environment entries, which remain readable through ordinary Environment file tools.

`SkillsPolicy.max_file_bytes` limits each `read_skill` file to 256 KiB by default. The reader rejects traversal and absolute paths. Environment reads use the catalog's pinned mount and provider generation, enforce the existing stat and byte-read permissions, and reject a path that crosses a mount or is observed to contain a symlink at or below the skill directory. Ordinary Environment file tools keep their own limits and disclosure contracts.

### Skills over MCP

A Host opts in by supplying `MCPServer` instances to `SkillsCapability(mcp_servers=...)` and constructing their FastMCP clients with `extensions=[SkillsClientExtension()]`. Reuse the same `MCPServer` instance in the Capability composition to also expose its tools. Skills and tools share the entered client and its logical-Run cleanup, independent of Capability preparation order. Legacy connections and servers without `io.modelcontextprotocol/skills` contribute no entries. `on_error="skip"` omits the server's skills on connection entry or list failure; a failed list does not disable that server's otherwise available tools. An explicit Host selection still fails if a requested name is absent from the resulting catalog.

The Run collects metadata from `skills/list` at catalog freeze. MCP sources follow file sources in the order declared by the Host, use `mcp:<server_id>` provenance, and share the catalog's `max_skills` and Host selection policies. A collision involving an MCP entry fails unless the Host explicitly supplies a `SkillsPolicy.conflict` preference. File-only conflict defaults are unchanged. The detached `BoundSkillCatalog.mcp_items` contains `MCPSkillCatalogItem` values (name, description, source ID, `SKILL.md` URI). The existing `items` field and its mount fencing retain their filesystem meaning. Both projections appear in the same freeze event. Plain scans through `SkillManager` remain filesystem-only.

For an MCP entry, `read_skill` maps its relative path to an exact URI in the frozen static manifest and sends `resources/read` on the originating client. It rejects unlisted paths before dispatch, applies the byte ceiling to the declared size and received bytes, verifies the returned URI, size, and SHA-256 digest, and compares all `SKILL.md` frontmatter fields with the listing. On a successful `SKILL.md` read it also returns `files`, the sorted relative manifest paths, without fetching supporting files. Transport IDs and URIs are absent from the tool arguments and catalog prompt; the Host catalog and access observation retain the original URI for attribution.

Dynamic entries are omitted. Content that changes after discovery fails against the frozen manifest; a later Run can discover a new manifest. The Agent cannot request arbitrary URIs or refresh the current Run through `skills/get`. The reader is noninteractive and grants no tool or workflow authority. It creates no Environment mount and writes no workspace files. Hosts that allow acting on remote skills with host-side execution tools must provide the extension's explicit per-skill approval for local code execution.

## Media, Documents, and Web Resources

Document conversion and web acquisition are separate optional Capabilities, each composing a reusable feature Toolset rather than contributing a catch-all Toolset. The Toolset owns model-visible schemas and per-call semantics directly over its natural provider ports; the Capability selects and binds fresh run collaborators, preserves provenance, and owns only Agent-loop lifecycle or hooks. Document conversion produces bounded text and explicitly owned extracted assets. Unavoidable blocking parsers run outside the event loop, and every temporary asset has one cleanup owner.

Video URLs use the default builder-owned `VideoUrlCapability`: it acquires bounded binary content for direct resources or attaches explicitly supported native YouTube URLs, then projects video compatibility and byte budgets only for the current request. [Video inputs](16-input-model-and-output.md#video-inputs) owns this contract. Environment files remain the `view` tool's responsibility, including explicit file-media understanding fallback. There is no `MediaReader` binding or catch-all `read_media` tool.

Reusable Web Provider operations live under `a13n_harness.providers.web`. A `WebProviderDefinition` declares validated configuration and credential models, metadata, and typed search/scrape callbacks. Its `open(configuration, credential)` path works without an Agent, Service account, catalog, or authorization placeholder. The resulting object implements the Web operation ports and can be supplied to a Host binding. Definitions, operation inputs, domain restrictions, and usage receipts have no dependency on Agent orchestration or Service. Importing Provider modules through the Harness package initializer does not eagerly import optional vendor SDKs.

A Host selects Web definitions through one [`ProviderCatalog`](22-provider-subsystem.md#catalogs) built from the built-in definitions and its own code-composed definitions; a duplicate Web type fails catalog construction. Built-in and Host-composed definitions use the same contract.

Web callbacks receive typed vendor inputs, bounded operation options, and a Web transport. The default transport closes its owned client and streamed response after every exchange, including failure and cancellation; an injected client remains caller-owned. Callbacks own other resources they acquire. Endpoint checks, bounded response parsing, fixed built-in API destinations, and no implicit redirects apply equally to embedded and hosted use. Search result filtering enforces normalized allow/deny restrictions. A scraper must explicitly advertise enforcement throughout remote fetching before restricted scrape is permitted; checking only an initial or returned URL is insufficient.

`WebCapability` owns search, scrape, fetch, and download. Search and scrape independently select an ordered `backends` route. Omitting `backends` considers native execution and all Host bindings in binding order; `[]` disables the operation. A non-empty list is exact, contains unique IDs, and permits the reserved `native` ID only at index 0. Each named Host ID must be bound for that operation or preparation fails with `web_search_backend_missing` or `web_scrape_backend_missing`. Host bindings can never use `native` as their ID.

`native` selects `WebSearchTool` for search or `WebFetchTool` for scrape. Pydantic AI uses the resolved Model profile to select native execution or retain the corresponding Host function as fallback. An unsupported explicit native-only route fails before dispatch. The operation's optional `native` settings apply only to its native tool and require `native` in any explicit route; `NativeWebSearchOptions.external_web_access` defaults to `true` (set `false` to opt into cached-only search where supported). Standalone capabilities that also provide either native Web tool conflict with a managed search or scrape route (`web_tool_conflict`).

Native operations use the Model provider's authority, usage and billing. Host execution uses the binding's transport, policy and providers. `WebCapability` takes one fresh `WebBinding` per run, including when its search or scrape route is native-only.

Search, scrape, fetch, and download each own independent `allow_domains` and `deny_domains` through their operation configuration. Each list has at most 256 normalized lowercase ASCII IDNA hostnames without trailing dots. One bare entry matches both its apex and subdomains at a DNS-label boundary. Wildcards, URLs, ports, credentials, paths, IP literals, and malformed hostnames are invalid. A deny match wins and an empty allow list is unrestricted. These restrictions do not replace live `WebPolicy` or Provider enforcement, and one operation's restrictions never apply to a sibling operation.

Destination authorization runs before transport work and on every redirect hop. Host transports receiving `WebDomainPolicy` check the requested operation's domain rule before DNS/network I/O and retain their policy, address checks, redirect limits, and credential-audience rules. Search filtering preserves provider order, can yield fewer or zero results, and does not refill the result count. Domain restrictions reject native-only routes and suppress native execution in mixed or implicit routes. Run allowed-host rules suppress native execution for both operations. A restricted scrape binding is valid only when `WebScrapeBackendBinding.supports_domain_restrictions` is explicitly true; unsupported restricted scrape fails before provider dispatch and never falls back to fetch. Non-allow permissions select the Host portion of managed mixed routes and reject any remaining active `WebSearchTool` or `WebFetchTool` for the restricted operation. These controls are not a network sandbox for shell, remote MCP, arbitrary plugins, or provider-internal operations.

Host search and scrape use independent ordered backend bindings. Each binding has a normalized `backend_id` and a fresh provider object; provider credentials and availability remain in `WebBinding`, never definition configuration or model arguments. Binding order is the default fallback priority. Explicit routes select only the named Host backends. Search and scrape never share a registry merely because one service can implement both provider protocols.

Omitting the `WebCapability` configuration constructs `WebConfiguration` from the documented `A13N_HARNESS_WEB_*` process environment variables. Environment values may select search mode, native search context size, scrape mode, one exact backend, or a comma-separated backend list; they never identify provider objects or carry credentials. An exact `*_BACKEND` takes precedence over the corresponding `*_BACKEND_PRIORITY`. Legacy `backend_priority` lists, including environment inputs, normalize to exact ordered routes. Passing an explicit `WebConfiguration`, including one loaded from a preset, is authoritative and performs no ambient environment merge.

The Toolset attempts ordered Host backends under one operation deadline. A provider error, invalid provider response, or provider exception advances to the next backend; timeout, cancellation, Harness `RunError`, policy denial, and post-result authorization failure do not. An empty valid search result or valid scrape result is success and does not trigger fallback. Host calls retain provider-neutral result projection and record successful provider receipts through `AgentContext.record_provider_usage()`.

`WebSearchProvider.search(WebSearchRequest(query, limit))` returns a `WebSearchResponse` with at most 100 `results` and optional provider `usage` receipts. Each result contains `title` (at most 4,096 characters), an HTTP(S) `url` (at most 16,384 characters), and `snippet` (at most 16,384 characters); title and snippet may be empty. The request query is nonblank and at most 4,096 characters, and the limit is 1–100. The model-visible `search(query, num=None)` tool clamps the requested count to `WebConfiguration.max_search_results` and returns the ordinary `{ok, results, showing}` success projection or structured `ToolFailure`. The existing disclosure and URL-redaction boundaries apply, including explicit truncation when the complete result cannot be disclosed. Provider selection and account diagnostics belong to the Host; model arguments never carry a credential or live backend reference.

`WebScrapeProvider.scrape(WebScrapeRequest(...), policy=...)` extracts one HTTP(S) URL within a finite byte and deadline budget. `WebScrapeResult` contains provider-processed `content: str`, original `source_url`, provider `canonical_url`, optional `title`, `truncated`, and optional usage receipts. It does not promise raw HTML or subpage crawling. The model-visible `scrape` tool uses this provider port only. `fetch` remains an independent direct-HTTP textual read with no provider selector or fallback; unsupported binary content directs the caller to `download` or a suitable media/document tool. `download` alone writes through `BoundEnvironment` file access. Search, scrape, and fetch do not require an Environment; download resolves Environment access when called.

The Web Toolset applies the explicitly selected async network client and live policy with finite redirects, deadlines, and byte limits. Every redirect is re-evaluated under current policy, and credentials remain audience-bound. A download reaches the workspace only through `BoundEnvironment` streaming operations and current Environment authorization; a URL never becomes Environment authority.

Remote content, converted text, metadata, and skill resources retain provenance and remain untrusted model context. Raw credentials, provider clients, temporary native paths, and live response objects never enter model results or `HarnessState`. Optional providers and conversion dependencies are inert until a Host selects the corresponding Capability.

## Compaction Capability

Compaction replaces an eligible history with a cache-friendly plain-text summary and a deterministic replay boundary.

```python
class CompactionPolicy(BaseModel):
    trigger_tokens: int

class BackgroundCompactionPolicy(BaseModel):
    enabled: bool = False
    blocking_threshold: float = 0.95  # 0 < value <= 1

class CompactionCapability:
    def __init__(
        self, policy: CompactionPolicy | None = None, *,
        background: bool | BackgroundCompactionPolicy = False,
        operator: CompactionOperator | None = None,
    ) -> None: ...
```

An explicit `trigger_tokens` remains an absolute Host-selected threshold and takes precedence. `CompactionCapability()` without a policy resolves the threshold at each eligible model-request boundary. Its ratio remains Harness-owned: an explicit `AgentSpec.model_characteristics.compact_threshold` wins, otherwise the `HarnessModelCharacteristics` default is 90%. The context window comes first from the effective native `RunContext.model.context_window`; if unavailable, the Capability falls back to Harness `model_characteristics.context_window_tokens`. Because the builder projects an explicit Harness window into the effective native Model profile, that managed definition takes precedence while remaining visible through the upstream API. The integer `trigger_tokens` observation rounds the ratio threshold upward so it names the first reachable token count that satisfies the ratio.

Automatic compaction first compares native `RunContext.context_window_used` with the ratio. If Pydantic AI cannot provide that value, the Capability falls back to the latest captured provider-reported input-plus-output token count divided by the resolved context window. The same latest token count is used for the bounded context snapshot and for an explicit absolute policy. If either required window or provider usage remains unknown, the Capability skips compaction on that boundary. It does not fail Agent construction, infer a window from the model name, or serialize messages to estimate tokens.

Compaction and dynamic context projection preserve exact history while tool calls await results, at suspended response boundaries, and when integrating deferred results. A model-level `RetryFeedbackPart` (or a legacy `RetryPromptPart` without a `tool_name`) immediately after a response rejects that response's function-tool batch before dispatch; those calls no longer await results and must not block future compaction or projection. This classification does not edit history or synthesize tool returns. Provider-executed native calls still require their own results, and a tool-specific retry resolves only its matching call. A retry before a new response does not retire calls from an earlier response. Older unanswered function calls remain protected while present in the history inspected by this guard; Pydantic AI owns their normalization into interrupted tool returns for outgoing requests and for older calls in history restored at the start of a new Run. Outgoing normalization does not rewrite the active history, so it does not by itself unblock later compaction checks within the same Run.

```mermaid
sequenceDiagram
    participant PAI as Pydantic AI
    participant Compact as CompactionCapability
    participant Model
    participant State as AgentContextState

    PAI->>Compact: RunContext and complete history before model request
    Compact->>Compact: resolve native window and usage, then Harness fallbacks
    alt threshold reached and request budget permits compaction
        Compact->>Compact: remove owned overlays from a detached history view
        Compact->>Model: same Agent and Model, full unchanged history plus plain-text compact request
        Model-->>Compact: plain-text summary
        Compact->>State: read retained semantic inputs and user steering
        Compact->>Compact: rebuild deterministic replay boundary
        Compact-->>PAI: compacted canonical history
    else no usage, below threshold, or insufficient request budget
        Compact-->>PAI: original history
    end
```

### Synchronous Execution

Synchronous execution is the default. When fewer than two requests remain under the native finite request limit, Compaction skips the summary request and leaves the original history unchanged, preserving the remaining opportunity for the pending ordinary request. A skip emits no compaction lifecycle or summary events. This boundary check uses current shared usage; native usage ceilings and Host admission still govern each subsequent dispatch.

After the threshold and request-budget checks pass, Compaction sends one detached copy of the complete history to the nested summary request, including committed overlays, thinking parts, and tool traffic. It does not trim history or select a retained suffix before summarization. The successful replacement builder consumes that same history view. On success, the Capability explicitly replaces `RunContext.messages` and returns the same replacement through `before_model_request`. Subsequent tool rounds and exported `HarnessState` therefore continue from the compacted history; returning a request-only snapshot does not replace durable continuation history. The original request context is not modified, so a failed compaction remains fail-open. The nested compact run is implemented by the same Pydantic Capability and a shallow copy of the current Agent. It keeps the effective Model, system prompts, instructions, and tool definitions cache-compatible, requests `str` output, preserves the effective `tool_choice` setting and explicitly instructs the model not to call any tools, and permits only one additional model request per summary attempt within all outer usage ceilings. The mandatory execution boundary also rejects any function-tool dispatch if a provider violates that request. It does not call or depend on the `summarize` tool or Handoff Capability. A run-local recursion guard prevents nested compaction.

The summary uses the cache-friendly continuation format: a `Condensed conversation summary` heading, `Analysis` and `Context` sections, and eleven numbered context entries covering intent, technical concepts, files/code, problem solving, pending tasks, current work, next step, past interactions, skills for continuation, files to inspect, and optional relevant note keys. Skill references and reread reminders follow [Skills and Discovery](#skills-and-discovery). The summary request prohibits tool calls and investigation: uncertainties are recorded in the summary for the resumed Agent to investigate.

A successful replacement has this fixed order:

1. one synthetic compact request preserving the stable system and instruction prefix;
2. one plain-text summary response marked as compact-retained content;
3. bounded retained ToolSearch discovery under [Tool Discovery Across History Replacement](#tool-discovery-across-history-replacement);
4. one restored-context request with a bounded reference to the immediately preceding visible assistant response when needed to resolve references;
5. the current logical run's initial semantic input and every public user steering input whose delivery into native message history has been observed.

The previous-assistant reference contains only non-empty visible text parts from the most recent applicable response. Multiple text parts are separated by blank lines. The reference is informational rather than a new instruction and is limited to 32,000 characters by retaining at most the first 24,000 and last 6,000 characters with an explicit truncation marker between them.

Retained user inputs preserve native structured `UserContent`, including multimodal values, rather than flattening them to text. They live in one versioned Capability-state namespace so repeated compaction within the logical run can reconstruct the same user context. The initial semantic input is applied when the run starts. Public steering becomes applied only when its native enqueue delivery event is observed or the identified request is already present at the current canonical model boundary; accepted or enqueued input that has not reached native history is not replayed. Unapplied public steering remains pending within the logical run and is re-enqueued when model recovery starts a replacement `ModelAttempt`. An ordinary later Harness run starts a fresh ledger, while a deferred-tool continuation restores the prior ledger because it resumes the suspended input boundary. Compaction does not clear the active ledger. Internal topology, process, or other Capability calls to `RunContext.enqueue()` are not retained as user intent.

The compact summary replaces tool traffic only after the nested request succeeds. It summarizes the complete conversation history, omits bookkeeping calls while preserving outcomes needed for continuity, and does not mechanically duplicate structured notes or tasks. Transient Environment, Notes, and Tasks projections are resolved again at the next ordinary request from their current authoritative state. Native multimodal compatibility remains owned by [Input, Model, and Output Boundaries](16-input-model-and-output.md#request-and-history-filters), and oversized tool results remain owned by [Tool Execution](07-tool-execution.md#dispatch-retry-and-results); compaction creates no estimator, spill, target-size trimmer, explicit compact tool, or durable message bus.

Synchronous summary generation, including foreground fallback, makes at most three attempts including the initial request. It uses the same transient-failure classification and capped exponential equal-jitter backoff as background generation. Each attempt receives a fresh detached copy of the complete input history; partial summaries from failed attempts are discarded. All attempts share the current Run's usage and admission limits, and each retry requires enough remaining request allowance for both the summary and the pending ordinary request. Cancellation interrupts backoff and propagates; Host refusal and permanent failures are not retried. These summary attempts are independent of foreground `ModelRecoveryPolicy` orchestration and do not repeat tool execution or history replacement.

After retries end, ordinary compact-run failures, including an empty plain-text summary, emit one bounded `compaction_failed` observation and leave the original history unchanged. This fail-open rule does not turn the compact summary into an authoritative durable fact and does not conceal provider context-limit failures if the original request still exceeds its actual window.

### Context Recovery

Context recovery handles native `ModelContextWindowExceededError` through normal compaction followed, when necessary, by bounded, lossy history reconstruction. Reconstruction requires native overflow in both the ordinary primary request and its applicable normal compaction request. Either failure may occur first. A failure for another effective Model or obsolete history does not qualify. An applicable already observed failure is reused rather than repeating the same summary request. A summary-only overflow, capacity estimate, unknown capacity, or unrelated provider failure does not authorize reconstruction. After a native summary overflow, ordinary dispatch can establish the second failure under normal model admission.

`AgentDefinition.context_recovery` and the corresponding `HarnessBuilder.build()` argument accept `ContextRecoveryPolicy(enabled=True, max_history_chars=24000, preserve_history=True)`. This default runtime policy is independent of optional proactive `CompactionCapability` and transient `ModelRecoveryPolicy`. After primary native overflow, Harness first reuses an applicable summary failure or attempts normal compaction through the same implementation, even when no proactive compaction Capability is installed. Successful compaction resumes from its semantic summary; native summary overflow permits deterministic reconstruction. Setting `enabled=False` disables this runtime path. At a valid model boundary, Harness replaces canonical conversational history with one deterministic synthetic user prompt while retaining the system/instruction prefix. It starts a new internal `ModelAttempt` in the same logical Run, with the same Environment, bindings, usage limits, deadline, cancellation and pending execution ownership. Historical calls and returns become quoted evidence; reconstruction never dispatches them. Exact deferred and unresolved tool boundaries remain protected.

The aggregate prompt budget is `max_history_chars` (default 24,000, minimum 2,048 characters), including wrappers, paths, truncation markers and resume guidance. Current system instructions and independently regenerated live overlays are outside this historical budget. This is neither an input-admission limit nor a guarantee that every Model will accept the result. Allocation prioritizes fixed notices and execution references, then the latest provenance-marked task-start input and subsequent user corrections, then the preceding assistant reference and recent trace, then older inputs and trace. Presentation preserves chronological order within these sections: older task/reference pairs, preceding assistant reference, latest task, corrections, trace, and resume/loss notices. Legacy inputs without provenance are labelled uncertain. Head/tail truncation is deterministic, and even the latest input is best effort.

The prompt directs the agent to continue the unfinished task, read retained history selectively, inspect uncertain side effects before repeating work, and ask when missing information materially affects the next action. Working notes, tasks, pending steering, Environment state and retained execution ownership remain in their existing stores. Runtime context owners regenerate their projections. Discovery restoration clears historical search responses rather than replaying executable tool traffic.

A Host may set `RunBindings.retained_history_directory` to an authorized Environment directory whose lifetime supports continuation. With `preserve_history=True`, Harness attempts one preservation write only when a current file reader is available. It publishes a reference after write and read-path verification. The readable transcript preserves source roles and ordering and labels content as historical evidence; it is not a resumable checkpoint. Preservation uses the existing Environment file API and its completion and cancellation behavior, with no separate recovery timeout or size ceiling. Cancellation propagates. `preserve_history=False` skips storage and records the loss. Missing storage, unavailable readers, permissions, serialization or write failures produce loss notices and still permit bounded reconstruction. Run-private spill storage is not used. Retention and availability follow the selected Host Environment's lifetime.

The versioned `a13n.context-recovery` Capability state records the consumed allowance, logical recovery scope, pending flag, outcome and bounded diagnostics alongside replacement history. A Host supplies `RunBindings.context_recovery_scope_id` when several Harness invocations continue one logical Host Run; otherwise the Harness Run ID is the scope. One reconstruction is allowed per scope, including checkpoint restoration and worker takeover. The resumed attempt suppresses new compaction, waiting and foreground fallback while retiring stale summaries through existing disposition rules. A repeated native overflow terminates with `context_recovery_exhausted`. A successful primary response ends the pending recovery attempt and allows normal compaction again, including for a later overflow in the same scope; that overflow never authorizes a second reconstruction and terminates with `context_recovery_exhausted` if compaction cannot resolve it.

Provider continuation must honor replacement history. The durable recovery marker disables prior-conversation/response seeds and cached-content seeds on later requests and restored Runs, even if context recovery is subsequently disabled. Effective native settings override Model defaults with explicit empty values where required; local message replacement alone is insufficient. Provider execution containers that do not seed conversational history remain unchanged.

Every lossy reconstruction emits a visible warning and a bounded recovery diagnostic, followed by its observed outcome. The warning remains visible after successful resumption and requires immediate root-cause investigation, starting with compaction configuration and unbounded tool output. Diagnostics identify both failures, effective Model/provider and available window facts, compaction configuration, projected historical text sizes, contributing categories and preservation loss. Raw historical payloads and provider error bodies are excluded from diagnostic logs. Recovery success does not resolve the underlying cause.

### Host-Triggered Compaction

`ExecutableAgent.compact(previous_state=..., instruction=None, ...)` performs one explicit compaction Run over a quiescent checkpoint. It requires neither `CompactionCapability` nor a threshold crossing. A pending tool boundary, retained tool execution, unrestored handoff, or pending compaction restoration fails with `compaction_boundary_pending` before summary dispatch; ordinary Run recovery settles that boundary first. Rejected compaction preserves the existing history and restoration marker. The Host owns exclusion against concurrent Thread progress, idle scheduling, and fenced publication of the returned State.

The summary request uses the executable's existing native Agent, Model resolution, system prompts, instructions, tool definitions, output configuration, and effective model settings. It receives the complete hydrated history without cold-start trimming, context projection replacement, or automatic compaction. Native same-role message normalization and provider mapping remain in effect. The appended request consists of built-in history-only/no-tools constraints followed by caller `instruction`; `None` selects the default continuation-summary guidance instead. Caller guidance replaces the default guidance, not the built-in constraints. No `tool_choice` override or schema-removing fallback is applied. The existing output mode must permit free text; native or prompted JSON output is rejected. Custom request preparation must preserve the historical prefix. Cache reuse still depends on stable Host configuration and provider cache policy.

The Run stops at the summary response, before function-tool dispatch and business-output validation. Tool calls, blank summaries, and provider failures fail the compaction without replacing history. It does not continue the business task or start semantic model recovery. Native usage limits and Host model admission apply; one remaining model request is sufficient because there is no following ordinary request.

After a valid summary, Harness exports the shared compacted-history shape with no replay of old user inputs and records pending runtime restoration. A completed `HarnessRunResult[str]` contains the summary and a complete, immediately saveable State after plugin unwind and cleanup. No ordinary Run is needed to finish compaction or save that checkpoint. Unrelated Capability state and State extensions follow ordinary Run import/export. The next ordinary Run performs discovery retention, CodeAct refresh, memory-cursor reset and `ContextRestoredEvent` delivery under that Run's current authority before model-context projection. A restoration failure belongs to that ordinary Run and leaves restoration pending for retry; it does not retroactively fail the completed compaction.

Once native compaction begins, `compaction_started` precedes preflight checks. Preflight rejection, summary, checkpoint-export and summary-notification failures emit `compaction_failed` and return a failed result with the original checkpoint, a safe error code/message and `failure.details.phase` (`preflight`, `summary`, `checkpoint`, or `notification`). Cancellation emits `compaction_failed` with `compaction_cancelled` and propagates through ordinary Run cleanup. Preparation, middleware and cleanup exceptions retain the ordinary Run error contract. The caller's input State is never mutated. The Host retains its original checkpoint on any failed result, exception or cancellation and records the failure separately; it never needs a failed-but-replaced checkpoint branch.

During the compaction Run, `CompactionSummaryEvent` listeners settle before checkpoint export so their Capability state is included in the candidate; successful export then emits `compaction_completed`. Both notifications are independent of later runtime restoration. The saved provenance prevents these notifications from being repeated by ordinary restoration. These observations do not acknowledge plugin/cleanup success or durable Host publication. Only a completed return permits the Host to publish the candidate under its expected-version or execution-ownership check. The Host reports saved success after that publication commits, and reports persistence failure or version conflict without replacing the selected checkpoint. Model execution and checkpoint storage I/O take place outside database transactions; the Host's short publication transaction owns the authoritative pointer switch.

### Background Execution and Result Application

`CompactionCapability(background=BackgroundCompactionPolicy(enabled=True), operator=...)` selects Host-owned background execution. `background=True` selects the same default policy. The immutable `BackgroundCompactionPolicy` owns `enabled` (default `false`) and `blocking_threshold` (default `0.95`, greater than zero and at most one). The operator is a trusted runtime collaborator, outside serialized configuration and Capability state. The compaction trigger remains independent: its default is 90%, and an explicit absolute token threshold is optional. Synchronous behavior remains the default.

`a13n_harness.compaction` owns `BackgroundCompactionPolicy`, `CompactionBasis`, `CompactionInput`, `CompactionResult`, `CompactionOperation`, `CompactionOperator`, `CompactionModelRequest`, `generate_compaction`, `apply_compaction`, and `compaction_disposition`.

- `CompactionBasis` identifies the operation and Thread, the canonical prefix's native message count and SHA-256 digest, and its semantic replay inputs. The digest compares a detached view excluding typed `SystemPromptPart` values only. It preserves message slots and ordering, including empty requests, every other field and part, and semantic content annotations with rebuilt part indices. Capture and application use the same comparison. An intervening Run may replace, reorder, add or remove system blocks without invalidating the result; edits to user, assistant, tool or media history still invalidate it. The original prefix remains in canonical history. Replay remains detached native input because the originating Run's semantic ledger may no longer exist.
- `CompactionInput` combines that basis with the projected summary request, request parameters, JSON model settings, remaining request allowance, originating Run and effective model selection. Model and Run identifiers supply Host dispatch and accounting attribution. Native values are encoded on capture and decoded afresh by accessors. The input contains no Agent, parent context, provider client or live execution authority. Request-only image splitting, compression and pruning, and video compatibility, materialization and byte-limit checks apply to summary generation and the merged foreground request without replacing retained originals.
- The cutoff is the latest complete prefix before the mutable outgoing request. A tool batch crossing that boundary stays entirely in the suffix. Capture and retries never advance that cutoff. Initial and delivered steering inputs enter replay only when they occur within the replaced prefix; pending inputs and suffix inputs are not replayed.
- `CompactionResult` carries only the basis and a nonblank summary. It is independently applicable after generation configuration has been discarded. Replacement messages are built at application time: current discovery, the preserved suffix and the new Run input determine restoration and the previous-assistant reference. New input participates only in reference selection, never in the old summary or replay.
- An operation retains its input and is `running`, `ready` with a result carrying an equal basis, or `failed`. Inspection and waiting are non-consuming. Digests check consistency; they confer no authority.

The Host operator admits at most one unacknowledged operation per Thread and makes submission idempotent by operation ID. It saves the ready result before sending a notification. Notifications are hints; execution and results survive closure of the parent Run according to the Host's retention policy. Cancellation of a foreground waiter does not cancel the operation. A persisted record does not recreate a live task after process loss: the Host reconciles lost work and retains its finite attempt budget rather than starting generation again on every Run.

`generate_compaction(input, request)` owns the summary directive, plain-text response validation, and finite transient retry loop. Its `CompactionModelRequest` callback performs one native model request with fresh Host authorization, usage admission, accounting and resource lifetime. The callback receives `CompactionInput` and reads fresh messages/settings/parameters through its accessors; it never invokes the parent Agent's tool dispatcher or shares its mutable usage and Capability instances. The captured model ID remains the attribution selection. The callback must account for every attempt, including failures, against the Host's aggregate foreground/background budgets. The input caps generation attempts by the captured remaining request allowance after reserving one ordinary request; that snapshot does not reserve capacity against concurrent foreground dispatch.

The default maximum is three attempts, including the initial attempt. Retries use `is_recoverable_model_failure` and capped exponential equal-jitter delays on the same fixed request. Cancellation, Host refusal, quota/context-window failures, empty summaries, and function-tool calls are terminal. The Host retains terminal outcomes, and storage or notification retry reuses the generated result. This is independent of foreground `ModelRecoveryPolicy` orchestration.

At each eligible model boundary, Harness inspects existing work before capturing new input. Harness owns the foreground/background decision for both the active Run and subsequent Runs; the Host supplies the operation's observed state, including interrupted work after process loss. Both the compaction trigger and blocking line use the synchronous path's most-recent model-response usage and context-window resolution, never cumulative Run usage. Compaction does not call `Model.count_tokens` or require an explicit `max_tokens` reserve to select a mode. With the defaults, usage below 90% continues normally, usage from 90% up to but excluding 95% submits background work, and usage at or above 95% selects synchronous compaction or waits for an existing operation. Equality reaches the blocking line.

The trigger gates new work independently of the blocking line. A trigger at or above the blocking line leaves no asynchronous interval: for example, a 98% trigger with a 95% blocking line continues without new compaction until 98%, then compacts synchronously. Harness neither adjusts nor rejects this configuration. Missing valid response usage starts no proactive compaction and does not force waiting on running work. An explicit absolute trigger with no resolved context window selects synchronous compaction when reached because no percentage-based overlap interval can be resolved.

| Outstanding operation | Context condition                                            | Harness action                                                                         |
| --------------------- | ------------------------------------------------------------ | -------------------------------------------------------------------------------------- |
| None                  | Trigger not reached or unavailable                           | Continue normally                                                                      |
| None                  | Trigger reached, usage below blocking line                   | Submit background work and continue                                                    |
| None                  | Trigger reached, blocking line reached or window unavailable | Compact synchronously without submitting background work                               |
| Running               | Usage below blocking line or unavailable                     | Continue normally                                                                      |
| Running               | Blocking line reached                                        | Wait for the same operation; apply success or evaluate synchronous fallback on failure |
| Ready                 | Applicable result, regardless of usage                       | Apply the result                                                                       |
| Failed                | Trigger reached                                              | Compact synchronously without resubmitting background work                             |
| Failed                | Trigger not reached or unavailable                           | Continue normally and retain the failure                                               |

Synchronous fallback summarizes current complete history, including input delivered after background capture, under current Run authority and shared usage/admission limits. It does not replay the old background request. A recursion guard also covers nested summary requests in background mode. Successful fallback refreshes discovery and dynamic context before media projection and ordinary dispatch. For a failed background operation, successful replacement records `skipped` against that old operation's basis together with the new canonical history; its summary was not applied. The Host can acknowledge that failure as recovered only after committing this checkpoint. Unsuccessful fallback retains the old history and operation, starts no more than one bounded synchronous retry sequence for that failed operation per Run, and returns the original request under the same fail-open rule as synchronous compaction. A later Run may attempt synchronous recovery again with fresh authority. Cancellation and Host admission refusal propagate, and switching execution mode never resets usage limits.

Latest response usage is a lagging occupancy signal: new tool results, overlays and inputs can still exceed the provider's window. Ordinary model admission and native [context recovery](#context-recovery) remain authoritative; compaction adds no estimator or separate capacity gate. After replacement, pre-compaction usage, including retained suffix responses and summary-generation usage, does not measure the restored context. Harness proceeds to ordinary dispatch and waits for fresh response usage before making another proactive decision. Ready-result incompatibility follows the disposition rules below rather than generating a second summary. Operator inspection, waiting and persistence errors propagate; a storage failure is not a generation failure and does not authorize duplicate model work.

Active and subsequent Runs share the same disposition decision and pure `apply_compaction(result, thread_id=..., messages=...)` history transformation. Active application uses `CompactionCapability.apply_result` for runtime writeback and the same retryable restoration path as resume. It operates directly on live history without exporting and re-importing State.

For a subsequent Run, the Host supplies the selected checkpoint and optional ready result together through `ExecutableAgent.run` or `stream`: `previous_state=checkpoint, compaction_result=result`, alongside ordinary input and fresh bindings. Harness hydrates the selected canonical history through the current `StateStore`, decides compaction before recovery or history merging, constructs the recovery plan from the resulting history, and reconciles system blocks to the current executable definition. History and disposition are published consistently before input delivery and model projection. The supplied checkpoint is unchanged; unrelated namespaces, authorized Environment continuation and unknown envelope fields follow ordinary resume semantics. There is no offline Host checkpoint rewrite step. Generation request snapshots remain unchanged for retry and cache reuse and confer no system authority on the resumed Run.

Both entry points validate Thread identity and existing disposition before comparing the normalized prefix. Matching complete history is applied. A changed or shortened prefix is terminal `skipped`, and the ordinary Run continues. A matching prefix at an unresolved tool, suspended-response or exact deferred boundary remains pending while normal recovery continues; a next-Run result is reconsidered only when supplied to a later Run. Wrong Thread, reused operation identity with a different basis, and corrupt or unavailable external references fail. Clear, handoff, incompatible history repair and forks cannot silently accept stale work. Occupancy decisions remain independent of disposition and never permit truncating the suffix.

Application records terminal disposition and pending runtime restoration in `a13n.compaction`. It stores no Input/Result inbox or scheduler state. On the next eligible model boundary, Harness rebuilds bounded discovery from identity-matched called-tool provenance and current definitions, refreshes CodeAct descriptions, and emits restoration and summary events before the first dynamic-context projection. This resets memory delivery cursors before fresh context is read. Current media rules and ordinary model admission apply to the resulting request. Restoration works without selecting `CompactionCapability` or an operator on the resumed executable. Listener failure or cancellation leaves restoration pending for retry; after successful restoration, later Runs do not repeat it.

The replacement is the standard compact boundary for the fixed prefix followed by every current native suffix message in order. It preserves suffix tool calls/results, multimodal inputs and delivered steering without re-executing tools. Only the frozen prefix's semantic input ledger is replayed. Version `1` of `a13n.compaction` stores the last processed `operation_id`, `basis_digest`, `disposition` (`applied` or `skipped`), and independent `restoration_pending`. Applied history sets restoration pending until all current-runtime listeners succeed. Both applied and skipped duplicate deliveries are recognized before prefix comparison. Reusing an operation ID with a different basis fails with `compaction_result_mismatch`. The bounded marker is sufficient because only one operation may remain unacknowledged per Thread; no consumed-ID collection is retained.

The Host queries `await compaction_disposition(committed_state, basis=operation.input.basis, state_store=...)` and acknowledges an operation as processed only after its normal fenced checkpoint commit selects the matching applied or skipped disposition and corresponding history. A candidate state or event is not acknowledgement. Failure before commit permits application to the old checkpoint again; commit success followed by lost acknowledgement permits harmless duplicate delivery. `restoration_pending` is independent: a committed applied marker may acknowledge processing while current-runtime restoration still needs retry. Until acknowledgement, inspection returns the same operation and Harness admits no new one, including within a long Run. The Host may commit and acknowledge ordinary in-Run checkpoints to admit later work. Background completion stores the independent result and waits when idle; it never updates a sealed parent checkpoint. Clear-context retires outstanding work under the same Host fence, and late completion must not reattach it; forks do not inherit pending work.

The one-unacknowledged-operation rule also applies after active application or skipping: subsequent boundaries observe the same operation as a no-op until Host retirement. A Host that saves checkpoints only at Run termination therefore admits at most one background compaction per Run. Harness does not retire or replace that operation to start a second one. A stale running or ready operation records `skipped`, preserves current history and the Host record, and permits foreground continuation subject to the independent capacity check. After the matching skipped checkpoint is committed, the Host retires the operation even if generation is still running. The Host owns cancellation or completion-and-discard of that generation under its retention policy; late completion must not reattach retired work. Failed records likewise remain visible and suppress background resubmission until successful synchronous recovery records the matching skipped disposition, or incompatible history makes them stale. Failed recovery leaves them retained for a later Run, with reconciliation and retirement owned by the Host. The Harness operator interface provides observation and submission, not a retirement API.

A Host may independently expire unused background work under its retention policy when no active Run consumer or generation owner holds it. Expiry preserves canonical history, fences late completion, and is distinct from acknowledgement of application or skipping. It can end idle failure suppression so a later Run evaluates new work under current authority. The Host defines the age threshold and cleanup schedule; [Harness UI retention](../a13n-harness-ui/03-local-storage-and-recovery.md#retained-background-compaction) owns its local policy.

A skipped operation emits no restoration, summary, or terminal compaction event. Hosts read its disposition from the selected committed checkpoint; a `compaction_started` observation does not guarantee a later completion event. The strict low-level `apply_compaction` transformation still raises `compaction_prefix_mismatch` for stale history; active and next-Run preparation decide `skipped` before invoking it.

### Context Restoration Notification

`ContextRestoredEvent` is a public native `CapabilityEvent` in namespace `a13n.context`, named `restored`, with immediate dispatch. Its `source` is `summarize`, `compact`, or `recovery`, and `operation_id` identifies the successful context operation. Handoff, compaction and context recovery emit it after constructing a valid replacement and before returning the replacement to the outer request pipeline. Failed or cancelled replacement does not emit it.

The emitter awaits Capability listeners so execution policy can record restoration-dependent state before the next canonical request checkpoint. Consumers must scope their policy to the relevant native Run rather than treating nested helper events as outer execution. This notification is not a persisted checkpoint, a claim of independent verification, or an additional context-replacement mechanism. Native writeback and Host publication retain their existing authorities. Summary display events remain separate observations.

### Compaction Summary Observation

After successful nested generation and replacement-history construction, compaction exposes the exact generated summary through the native Capability event channel. The summary remains separate from normal assistant output and is correlated to its compaction operation. Failure and cancellation do not publish successful-summary content. This process-local observation does not promise a persisted continuation or installed outer-history snapshot. [Events and Usage](12-events-observability-and-usage.md) owns the event shape and lifecycle distinction.

## File Memory

`FileMemoryCapability` mounts Host-opened file memories. It is an ordinary model-context Capability: its run-frozen instructions list each mount with its access and guide, its Toolset contributes the `memory_file_*` tools, and it contributes escaped `INPUT_PREAMBLE` blocks. Native execution projects them only at a run's first input and clears its cursors on `ContextRestoredEvent` from its own run. ACP projects at external prompt boundaries without entering the native model loop. Both use the Host's supplied cursors to skip unchanged memories. [File Memory](21-file-memory.md) owns the store contract, file format, tools, context budget, cursors, and the local directory store.

## Record Memory

`RecordMemoryCapability` mounts Host-opened record memories in the same way: run-frozen instructions list each mount with its access and guide, its Toolset contributes the `memory_record_*` tools, and it contributes escaped `INPUT_PREAMBLE` recall blocks only at a run's first input, with the records closest to the input's text in each mount whose recall is on. A failed or slow recall is skipped. After `ContextRestoredEvent` from its own run it delivers nothing more in that run. [Record Memory](21a-record-memory.md) owns the store contract, Memory Providers, tools, and recall.

## State Ownership

| State                                        | Owner                                                                                   |
| -------------------------------------------- | --------------------------------------------------------------------------------------- |
| Active Pydantic messages                     | `HarnessState.message_history`                                                          |
| Embedded task snapshot and notes             | Working State Capability; inline children can receive an explicit task view             |
| Provider-backed task data and scope          | Host task provider; Working State exports only an optional observed cursor              |
| Pending handoff and logical file references  | Owning context Capabilities                                                             |
| Loaded skills or discovered tools            | Owning discovery Capability                                                             |
| Memory content and file context cursors      | Host-opened memory stores and Host-persisted `MemoryCursors`; nothing in `HarnessState` |
| Retained semantic inputs and user steering   | Mandatory steering bridge namespace when compaction, handoff or context recovery is on  |
| Monitored-process tasks and completion route | Host collaborator; Capability state can retain only incorporated completion IDs         |
| Temporary media/document/web content         | Owning Capability or selected provider until bounded projection and cleanup             |
| Portable multi-Environment backend state     | Explicit `HarnessState.environment_states`; backing-target authority remains Host-owned |
| Host delivery, counters, and scheduler work  | Host                                                                                    |

## Resume and Delegation

A resumed run registers Host-authorized Environment sources, imports messages and Capability state, and resolves working-state, skill, and model-facing Environment content through fresh run-bound behavior. Dependent Environment access calls the source's `ensure_ready()` and opens an independent execution. Portable `environment_states` can be a fallback only in an explicit unmanaged/import flow; managed Host state wins. Rendered mount context is not restored as authority. The first eligible ordinary model boundary receives a fresh request-hook snapshot without consulting any prior run's mount identity; if execution begins without ordinary input, one trusted startup boundary can carry it. A provider-suspended tail remains untouched until a later ordinary boundary. Fresh policy can remove access that existed in an earlier run.

A child run receives an explicit context seed and a fresh `AgentContext`. Parent messages or summaries transfer only when delegation policy selects them. Inline `SubagentCapability` stores each child's private `HarnessState`, including its independent message history, for later inline continuation. Async mode stores only the operator backend selector and bounded portable projection; any real child Thread state remains operator- or Host-owned. Parent and child never share mutable message lists, a whole `AgentContextState`, or a whole `AgentContext`; only the Working State task cell can cross the inline state boundary.

## Failure Semantics

| Failure                                                                                          | Result                                                                                                            |
| ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| Imported messages are invalid                                                                    | Run creation fails before provider work                                                                           |
| Optional dynamic guidance is unavailable                                                         | Owning Capability omits it and emits a diagnostic                                                                 |
| Required guidance fails                                                                          | Run fails before model work with a bounded error                                                                  |
| Shared task binding is missing or incompatible                                                   | Inline child dispatch fails before child model/tool work                                                          |
| Task claim conflicts or uses a stale version                                                     | Typed conflict; the existing task owner and state remain unchanged                                                |
| Structured question cannot be correlated or validated                                            | Deferred resume fails under [Tool Execution](07-tool-execution.md#structured-user-questions)                      |
| Skill catalog is invalid or ambiguous                                                            | Run preparation fails before model exposure                                                                       |
| Host skill selection names no discovered skill                                                   | Run preparation fails before instructions or skill-path publication                                               |
| A catalog-bearing Environment route changes during scanning or run use                           | The bound scan or next model/tool boundary fails with `skill_catalog_stale`; unrelated mount changes remain valid |
| Monitor binding is missing or no longer live                                                     | Process start or completion attachment fails explicitly                                                           |
| Resource exceeds policy or conversion fails                                                      | Owning tool returns a bounded typed failure and cleans its partial assets                                         |
| Synchronous compaction output is invalid                                                         | Original history remains active                                                                                   |
| Background summary is empty or contains function-tool calls                                      | `compaction_summary_invalid`; the operation fails without dispatching tools                                       |
| Background result belongs to another Thread or reuses an applied identity with a different basis | `compaction_result_mismatch`; history remains unchanged                                                           |
| Running or ready compaction no longer matches the canonical prefix                               | Record `skipped`, preserve history; Host retires after the matching checkpoint commit                             |
| Background operation fails                                                                       | If the common trigger is reached, try bounded synchronous fallback; otherwise retain the failure and continue     |
| Provider rejects the compacted request for native context overflow                               | Apply normal context recovery policy without a separate compaction capacity gate                                  |
| Context exceeds the provider limit after policy                                                  | Model step fails with a bounded context error                                                                     |

## Boundaries

| Concern                                          | Owner                               |
| ------------------------------------------------ | ----------------------------------- |
| Dynamic context validation and structural commit | Harness model-context coordinator   |
| Owned-overlay cleanup during history replacement | Compaction and Handoff Capabilities |
| Instruction and history composition              | Pydantic AI and owning Capabilities |
| Active messages and namespaced run state         | Harness                             |
| Application conversation and display history     | Host                                |
| Provider context limits and request acceptance   | Model provider                      |

## Trade-offs

### Direct Pydantic Composition vs. Context Framework

Direct instructions, public model-request hooks, native enqueue, and Capability composition keep one ordering and lifecycle model. Cross-cutting context inspection is less centralized, so first-party Capabilities provide bounded events and observations for diagnostics. Keeping run-specific topology out of `get_instructions()` preserves the provider-cache prefix at the cost of repeating a bounded snapshot on relevant user turns.

### One Working State Capability vs. Independent Managers

Tasks and notes share tool presentation and one state owner without turning `AgentContext` into a collection of managers. Their separate request overlays preserve distinct recall semantics while retaining one storage namespace and lifecycle. A typed task cell supports atomic parent/child coordination, while notes, messages, and unrelated Capability state remain isolated. Handoff owns narrative continuity, automatic compaction owns history reduction, Notes own structured session facts, and Tasks own structured execution state; these Capabilities coordinate through instructions and fresh projection rather than direct dependencies.
