# Input, Model, and Output Boundaries

## Design Position

The Harness preserves native Pydantic AI input, Model, settings, profile, messages, deferred values, and output semantics. It adds these narrow boundaries:

1. normalized code-first semantic input visible to Harness middleware;
2. developer-facing native Model inference and deterministic patch composition;
3. input-only convenience layers that immediately materialize selected model-characteristics and model-settings aliases;
4. optional fresh run-scoped resolution of a logical model ID;
5. one automatic request-correlation header derived from the active Thread;
6. default-on exact one-shot provider-history self-healing with an explicit build-time opt-out;
7. bounded logical-run recovery after a recoverable model interruption;
8. optional native image generation with Host-owned saving.

It does not add a hosted input wire format, durable model registry, serialized settings/profile system, provider route-pin schema, output mode, or Capability-only retry framework.

## Native Live Input and Output

`ExecutableAgent.live()` accepts a native `RealtimeModel` and native realtime settings, rather than resolving an ordinary request/response Model. Its `send`, `send_audio`, `stream_audio`, `commit_audio`, `clear_audio`, `create_response`, and `interrupt` methods delegate to the native session and preserve provider-profile restrictions. `interrupt` accepts mutually exclusive `played_ms` and `played_bytes`; native byte-based playback accounting requires one audio subscriber. Live is conversational and returns no validated business output; ordinary `run` and `stream` retain their output contracts.

Call settings override model settings by key. Harness fills missing settings for the built-in Live adapters:

- Gemini Live, OpenAI Realtime (including Azure), GPT-Live and xAI use the native reconnect policy (three attempts per drop, up to 50 reconnects per session). An explicit Gemini session-resumption opt-out also suppresses the reconnect default. The adapter validates explicit combinations.
- Gemini Live enables native context compression with provider defaults. OpenAI and Azure Realtime default to retention-ratio truncation at 0.8. GPT-Live keeps provider storage off by default.

`ExecutableAgent.live(previous_state=..., compaction_result=...)` applies a ready [background summary](09-context-and-memory.md#text-targets-and-live-checkpoints) to hydrated canonical history before projecting the provider seed. It preserves the complete suffix. The real session builds visible tools and CodeAct from the new seed and current definitions, emits restoration events and clears pending restoration only after listeners succeed. WebRTC offer preparation cannot confirm restoration. The active call keeps its own context until it closes.

The provider seed preserves text, transcripts and tool-call pairs. It includes user and tool images and retained user speech only when the target profile supports seeding them. Omission markers stand in for unsupported media, including assistant files and untranscribed assistant audio. Checkpoints, pre-dispatch tool cuts and results preserve the canonical history selected at admission followed by the new session messages. Provider compression and seed conversion affect only provider context.

During a recoverable transport drop, Live discards stale audio and desktop frames. In-call recall counts the UTF-8 bytes of successfully sent chunks and confirms only complete blocks. Startup memory delivery and terminal transport failures propagate. Discrete commands raise on failed delivery; Hosts can use `is_reconnecting_send` to report an unknown outcome without replaying the command.

Initial model-context projection supplies the connection instructions when a Live Run opens; it does not fabricate a canonical user message. After connection succeeds, this projection is confirmed connection-local context exposed through the same read-only history query. Successful local tool execution and accepted external deferred results recompute context and receive selected blocks as supplemental native tool-result content before automatic continuation. Snapshot producers compare connection-local history. Run-scoped notification producers keep confirmed initial lists and changes across reconnect; a dropped pending send remains eligible. Native transport replay of existing setup or history does not constitute a new application notification. For every producer, the bridge commits exactly their returned blocks. Native tool scheduling is unchanged: an already prepared result can arrive after another call's newer snapshot without replaying the older value. Selected content retains its source, key, placement, digest, and display metadata in canonical native history.

Only a native session result observation after successful local send, with the expected supplemental content, adds confirmed presence. Prepared, failed, interrupted, or missing-content results cannot establish presence. Pending delivery makes the latest value for an affected identity unknown while preserving already confirmed historical presence. Overlapping deliveries remain unordered after call-order event replay; a later unambiguous confirmed delivery establishes the latest value again. Connection-local observations are discarded on reconnect and never serialized as durable last-hash state. Live does not promise wire-time deduplication or provider acknowledgement. Existing return values, supplemental evidence, and metadata remain intact through Harness rendering. Approved calls use the normal local execution boundary rather than projecting a second time through their approval result. Tool schemas are fixed when the native session opens; local preparation and policy can still refuse later calls, but Live does not promise mid-session tool-schema advertisement or graph/model-request hooks.

### Live Desktop

`ExecutableAgent.live(desktop=LiveDesktopConfig(...))` exposes a run-scoped `stream.desktop`. An Environment share names a mount and optionally one display; a `guide` configuration without a mount accepts Host JPEG frames through `offer_frame(jpeg, width=..., height=...)`. Host-pushed sharing keeps only the latest pending frame. `switch` selects the source or mode, `pause` and `resume` suspend and resume delivery, and `yield_control` changes the share to guide mode while keeping the view. The controller closes its capture context with the Live Run. See [screen streaming and live control](08-environment-integration.md#screen-streaming-and-live-control) for tool admission and cancellation.

Harness sends silent JPEG frames when the native profile accepts images without a response. The default Environment capture is at most one frame per second, capped at 1280 pixels on the longest axis, with duplicate frames skipped. OpenAI Realtime is excluded from continuous desktop input; response-only image and audio-only models also skip silent capture. When silent desktop capture is enabled, the default native image-history cap is zero. An explicit `retain_images_max` overrides that cap.

A Host can supply a `frame_delivery` async context manager factory in `LiveDesktopConfig` to bind each model-visible frame to Host authority. Yielding `False` skips the send; yielding `True` scopes the provider send, so successful exit after the yield observes a completed send. Provider failure or cancellation exits exceptionally. This scope applies to delivery only.

Before forwarding a provider reconnect, Harness advances the Environment share epoch, clears annotations and invalidates observation anchors and pending input. Dispatched input retains its receipt. Active capture reopens the screen stream and requires a fresh delivered frame for live coordinates. Paused shares remain paused and capture errors persist. Host-pushed Guide keeps its latest pending frame. A reconnect with `state_restored=false` yields Control to Guide; a restored session keeps the selected mode.

For optional native async tools, Live Desktop enables non-blocking dispatch. Google Live defaults to `google_turn_coverage="all_video"` so speech and typed turns can include the video feed. A Host constructing `GoogleRealtimeModel` passes `google_live_profile(model_name, settings)` when selecting `gemini-4-live` `LOW`, `MEDIUM`, or `HIGH` thinking. Those levels require always-async tools and omit function-response scheduling; `MINIMAL` uses the base profile.

The optional `OverlayCapability` (`a13n.overlay`) exposes `overlay_set` for application-rendered boxes, ellipses, arrows, points, and labels in `normalized_1000`. Upserts replace by ID, removals delete by ID, and clear resets the overlay. Each update publishes a full `a13n.desktop.overlay` snapshot with revision, target, at most 16 items, nullable virtual cursor, and nullable TTL (3 seconds by default). Executed pointer tools update the virtual cursor. An ordinary Run uses the capability's optional `default_target`, such as a mount with no display ID and share epoch `0`. A Live Desktop overrides the target with its share epoch and selected mount even when continuous capture is disabled. Barge-in, yield, pause, share changes, and close clear the active overlay. A paused share rejects annotation updates until the next share is bound on resume. Rendering and TTL expiry are Host presentation concerns; overlay data does not enter desktop pixels or the Environment.

## Input

```python
type NativeRunInput = str | Sequence[UserContent]
type RunInputValue = str | Sequence[UserContent | ContentItem]


@dataclass(frozen=True, slots=True)
class ContentItem:
    value: UserContent
    metadata: ContentMetadata


@dataclass(frozen=True, slots=True)
class RunPreparationContext:
    run_id: str
    instance: AgentInstanceContext
    environment: Environment
    metadata: Mapping[str, JsonValue]


type RunInputFactory = Callable[
    [RunPreparationContext],
    Awaitable[RunInputValue],
]


@dataclass(frozen=True, slots=True)
class SemanticRunInput:
    value: str | tuple[UserContent | ContentItem, ...] | None
```

`run()` and `stream()` accept either an immediate value or one async factory, never both. The factory runs exactly once after Harness has registered inert Environment sources and atomically published the initial mount set, but before plugin middleware or Pydantic execution. Its dependent Environment operations trigger first-use readiness. It can use trusted run identity, metadata, scoped readiness, and the registered Environment without depending on `DynamicEnvironmentCapability` or receiving a live Pydantic run handle.

Normalization rules are deliberately small:

- `None` means no new input and does not manufacture an empty prompt;
- a string must be non-empty;
- a `Sequence[UserContent | ContentItem]` must be non-empty and is copied to a tuple;
- bytes and non-sequence values are rejected.

### Content Annotations

The Harness owns `ContentItem` and `ContentMetadata`. A `ContentItem` pairs one native `UserContent` value with presentation annotations: `display` defaults to true, `source_id` is optional, `media` defaults to false, and opaque JSON application references are preserved. These annotations grant no authority and are not model instructions. Native `TextContent.metadata` is accepted as application metadata at input normalization; native media `vendor_metadata` contains provider options only, such as `detail`, `fps`, and `media_resolution`.

`ContentMetadata.preview` is an optional display-only string, omitted from serialized metadata when absent. A Host can supply a bounded excerpt when the native value is an external reference or placeholder; the Host bounds the excerpt and owns retrieval and expansion of the original. The preview grants no access and never replaces or augments the native input.

Execution unwraps envelopes before the native Agent or provider sees input. Authored input and steering remain native `UserPromptPart` values. Canonical `ModelRequest.metadata['a13n.content']` stores annotations as a mapping from decimal part-index strings to ordered per-item metadata objects. A string prompt has one item. The item count must match its prompt, and native message/state JSON serialization preserves this mapping.

Content and annotations travel together through Harness-owned part insertion, replacement, removal, request merging, replay, and system-prompt reconciliation (missing or unusable positional annotations fall back to visible defaults). Primary annotations bind before model-context projection appends generated user-role parts and stay scoped to the current primary attempt; recovery attempts use their own hidden annotations, while compaction/handoff replacements preserve retained input requests' annotations and delivery identities. Live input, transcript history, retained display history, and excerpts share this annotation-aware projection; cache markers stay model-only and media `vendor_metadata` never supplies presentation annotations.

Plugins receive `SemanticRunInput` and can replace it through the same normalization. The trusted `AgentContext` cannot be replaced. Hosted correlation, content references, artifact policy, and transport schemas belong to the Host adapter that creates native Pydantic `UserContent` before calling the Harness.

`DeferredToolResults` is not user content and does not enter `RunInputValue`, `SemanticRunInput`, or plugin input rewriting. The Harness accepts the following separate correlation envelope:

```python
@dataclass(frozen=True, slots=True)
class DeferredToolResume:
    requests: DeferredToolRequests
    results: DeferredToolResults
    recovery: bool = False
```

`requests` is the exact terminal pending value returned by the prior Harness run or accepted by the Host, not a value reconstructed from message metadata. `run()` and `stream()` accept it through `deferred_resume=` together with prior `HarnessState` and fresh bindings. The Harness verifies request/result categories, complete coverage, pending message identity, and the current assembled surface before forwarding only `results` through Pydantic AI's native `deferred_tool_results=` parameter on the first `ModelAttempt`. A later `ModelAttempt` uses the already incorporated public message history and receives no deferred results again. Both nested values are defensively detached. The envelope carries no authority and is not stored wholesale in `HarnessState`. The Host retains accepted input until its continuation incorporates it; `recovery=True` restores only unanswered facts through the pending-call recovery policy, never old approval grants, as defined by [Snapshot and Resume](10-snapshot-and-resume.md#restored-pending-tool-calls); the full validation and Host boundary is owned by [Tool Execution](07-tool-execution.md#approval-and-deferred-calls).

## Model Construction and Resolution

The Harness exports one optional developer-facing construction helper while retaining native Pydantic `Model` as the universal boundary:

```python
type ModelProviderFactory = Callable[[str], Provider[Any]]
type GatewayModelProviderFactory = Callable[[str, str], Provider[Any]]
type ModelPatch = Callable[[Model], Model]


class ModelHttpRetryConfig:
    attempts: int = 5
    backoff_multiplier: float = 1.0
    max_wait_seconds: float = 30.0
    retry_after_max_wait_seconds: float = 300.0
    status_codes: frozenset[int] = frozenset({429, 502, 503, 504})


def create_model_http_client(
    *,
    timeout: int = 600,
    connect: int = 5,
    transport: httpx2.AsyncBaseTransport | None = None,
    retry: ModelHttpRetryConfig | None = DEFAULT_MODEL_HTTP_RETRY_CONFIG,
) -> httpx2.AsyncClient: ...


def infer_model(
    model: Model | str,
    *,
    provider_factory: ModelProviderFactory = infer_provider,
    gateway_provider_factory: GatewayModelProviderFactory | None = None,
    common_headers: Mapping[str, str] | None = None,
    patches: Sequence[ModelPatch] = (),
) -> Model: ...
```

`infer_model()` is convenience composition, not a second Model interface. It follows these rules:

1. A native `Model` passes through without provider inference. A string is normalized at this single compatibility boundary: bare `openai:` selects the modern Responses API as `openai-responses:`, while `gemini:`, `google-gla:`, and `google-vertex:` normalize to `google-cloud:`. Other strings retain upstream Pydantic semantics.
2. An ordinary provider string uses the supplied `provider_factory`. The literal `gateway@provider:model` form always uses Pydantic AI's public Gateway Provider; Pydantic owns its standard environment configuration, provider client, authentication, and lifecycle. Any other `<name>@provider:model` form requires `gateway_provider_factory`; the Harness passes the normalized gateway and provider names while the factory owns provider construction, credentials, endpoint selection, optional SDK dependencies, retry transport, and any HTTP client.
3. `patches` run synchronously in declaration order after base inference. Every patch accepts and must return a native `Model`. This is the maintained extension point for Harness or application-specific Model wrappers, profiles, transports, and compatibility fixes without replacing Pydantic's Model contract.
4. Non-empty `common_headers` add an outer `RequestHeadersModel` after patches. It case-insensitively merges those defaults into native `ModelSettings.extra_headers` for both request and streaming request paths; request-specific headers win, including when their casing differs. The wrapper does not mutate caller mappings or the wrapped Model, inspect header meanings, or persist or emit values.
5. The returned object is always a native `Model` and can be passed directly to `HarnessBuilder.build(model=...)`, an `AgentDefinition`, or a `RunModelResolver`. A caller can bypass this helper completely and provide any self-constructed native Model.

`create_model_http_client()` is a narrow constructor for Pydantic AI's public `httpx2` provider-client and `AsyncHTTPX2TenacityTransport` surfaces. It requires positive integer timeout values and creates a new caller-owned client whose default connect timeout is `connect` and whose read, write, and pool timeouts are `timeout`. The default frozen `ModelHttpRetryConfig` makes at most five total attempts for explicit `httpx2` timeout, connection, and read errors plus HTTP `429`, `502`, `503`, and `504`. It respects `Retry-After` up to 300 seconds and otherwise uses exponential backoff with multiplier 1 and a 30-second maximum. The supplied `transport` is the wrapped underlying transport; `retry=None` disables automatic retry. Invalid configuration fails during construction.

Without an explicit `transport`, the client uses `httpx2`'s standard environment proxy routing (`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`, and their lowercase forms), including upstream precedence and bypass matching. Both direct and proxy transports receive the same retry policy and are closed with the client. Supplying a `transport` retains caller-owned routing instead of applying environment proxies. Hosts need no additional proxy configuration surface. This routing does not relax provider endpoint validation or change SDK-owned transports that do not use this helper.

This retry is Pydantic AI's lowest HTTP layer: the Model never sees intermediate attempts. It does not retry model validation, Tool execution, Harness recovery, provider SDKs that do not accept `httpx2`, non-replayable request bodies, or failures raised while a response stream is consumed after the transport returns. Exhaustion re-raises the final exception. Retries can add latency and duplicate provider cost when a connection fails after request transmission, so Hosts may provide a narrower config or disable retry under a larger end-to-end deadline.

The helper accepts no headers, credentials, endpoint, or provider configuration. Dynamic and common request headers remain `ModelSettings.extra_headers`, and a native request-level `ModelSettings.timeout` overrides client defaults according to the selected Pydantic provider. Integrations needing phase-specific timeout values or a different Tenacity policy may construct any compatible `httpx2.AsyncClient` directly.

Provider factories and patches are caller-owned synchronous construction collaborators. If either creates a client or another resource, its owner retains and closes that resource under its own explicit lifecycle. `RequestHeadersModel` delegates the native Model async context-manager lifecycle but does not invent a separate close contract. The Harness transport helper likewise neither attaches a client to a provider nor writes Pydantic private lifecycle fields. Missing provider dependencies fail through the selected provider integration.

Every built Agent also receives one thin Pydantic `ResolveModelId` Capability. It uses the fresh `AgentContext.model_resolver` only when Pydantic asks to resolve a string model ID.

```python
class RunModelResolver(Protocol):
    def __call__(
        self,
        context: ModelResolutionContext[AgentContext],
        model_id: str,
    ) -> Awaitable[Model]: ...
```

An async function or async callable object can satisfy this protocol structurally; callers do not subclass or register an implementation.

Resolution follows these rules:

1. A concrete `Model` supplied through `AgentDefinition.model` or `HarnessBuilder.build(model=...)` is used directly and does not call `RunModelResolver`. Its `AgentSpec.model` must be `None`.
2. A string selected only by `AgentSpec.model` reaches the thin resolver after the fresh run context exists.
3. With a `RunModelResolver`, the resolver calls the async callable directly and requires a native `Model`; an invalid value or exception becomes `ModelResolutionError`.
4. Without a resolver, the thin Capability calls Harness `infer_model()` with the builder's optional `gateway_provider_factory`. This makes Harness compatibility aliases and `gateway@` routing the default string path rather than delegating to a separate Pydantic inference call.

Resolution precedence is concrete Model, then fresh `RunModelResolver`, then Harness `infer_model()`. The Harness has no second provider profile, provider settings, registry, or route envelope. Harness-owned `AgentSpec.model_characteristics` contains explicit lifecycle and behavior characteristics, including native media-understanding capabilities. Its `context_window_tokens` is the sole deliberate overlap with native `ModelProfile.context_window` and is projected after any of the three resolution paths; no other provider profile field is copied or inferred. A hosted worker that requires fail-closed logical aliases supplies a binding whose own trusted configuration returns an allowed Model or raises. The builder-level gateway factory is construction policy shared by every recursively built child; current-run credentials or authorization remain in `RunModelResolver`.

`RunBindings` supplies a fresh resolver for each logical Harness run. The same resolver and `AgentContext` are shared by all internal recovery attempts. Pydantic's `ModelResolutionContext` carries the effective Agent dependencies and native resolution semantics. Freshness applies to current-run authority, credentials, policy, and affinity; the callable may reference a Host-owned concurrency-safe provider client whose lifecycle is broader than the run.

### Responses Transport

The shared `openai.responses` provider adapter accepts native `openai_transport="http" | "websocket"`. API-key and [Codex](16a-model-authentication.md#codex-request-lifecycle) Models retain the native HTTP default. Applications own explicit creation defaults in Model settings. Effective native settings decide transport after Model and request settings merge. Pydantic AI supplies `openai_previous_response_id="auto"` for WebSocket mode only when neither a previous-response nor conversation setting is present; Harness does not inject a competing default.

An entered Model owns reusable connections across its model requests and tool loop. Pydantic AI owns socket leases, concurrency routing, `store=false` history metadata, incremental continuation, idle-connection replacement and HTTP fallback. A connection-establishment failure can use HTTP; a rejected handshake status retains its native error classification. An ambiguous failure after response dispatch is not transparently replayed by Harness. Explicit HTTP bypasses socket reservation. Connection reuse is process-local and is never persisted in Harness State.

The adapter validates the actual Responses WebSocket endpoint through any supplied Host endpoint policy before connecting, with `ws`/`wss` mapped to HTTP(S) for policy evaluation. It refuses redirects and honors the Host's standard environment proxy routing and outbound TLS setting. Direct handshakes apply the shared [outbound endpoint policy](22-provider-subsystem.md#outbound-endpoint-policy) and preserve the original WebSocket authority. An optional Host response-byte budget bounds each WebSocket message and the cumulative received response bytes; bounded connections use one native response lane, with concurrent requests following native HTTP fallback. The [transport event](12-events-observability-and-usage.md#first-party-event-contracts) reports the delivered transport rather than the requested preference.

### Automatic Request Affinity

Every built Agent includes one mandatory final model-request Capability. It adds eligible, enabled defaults from the active Thread after model selection and settings preparation for each attempt, including fallback and sticky routing. Each attempt starts with its own settings; a default derived for one candidate does not carry over to another:

```text
affinity_id = derive_model_affinity_id(AgentContext.thread_id)
ModelSettings.extra_headers[configured_session_affinity_header] = affinity_id
ModelSettings.openai_prompt_cache_key = affinity_id
```

`a13n_harness.model_affinity.derive_model_affinity_id(thread_id)` derives a UUID v5 using the fixed namespace `abaa2d61-05a5-4e7b-b89c-44e34066e70a` and the exact UTF-8 Thread ID, without trimming, normalization, prefix removal, or UUID passthrough. Its wire representation is the canonical 36-character lowercase hyphenated UUID. The namespace, algorithm, and representation are stable compatibility contracts. The function has no persistence, random input, clock, process, Model, Provider, or Run dependency; reconstructing the same Thread derives the same value. Internal Thread identity, continuation state, events, and telemetry remain unchanged. Gateway defaults, automatic prompt-cache keys, and bound Codex native session defaults share this derivation. Explicit native settings retain their existing precedence and are never transformed. This bounds the format but does not promise acceptance by every provider or confer authority.

Upgrading from raw Thread affinity changes the automatic outbound value for existing Threads once; upstream cache or routing affinity may reset. No state migration or configuration rewrite is performed. Embedded callers that require the previous wire value can explicitly supply it through native settings, subject to their Host's existing validation policy.

The gateway session header is opt-in via `HarnessBuilder(session_affinity_header: str | None = None)`. The name is validated as an HTTP field name, normalized to lowercase, and cannot replace transport, authentication, attribution, or native session protocol headers. A Host must select a transport that consumes `extra_headers`; the Harness does not detect gateways or promise routing or pinning. The shared `model_affinity` presets are authoring suggestions whose persisted result is a concrete, freely replaceable header name. They do not select a routing policy. The cache key is independently enabled by default and eligible only when the final request Model's `model_name` begins with `gpt-` immediately followed by an ASCII digit, optionally preceded by exactly one `openai/` namespace. Matching is case-sensitive, does not trim whitespace, and does not strip arbitrary prefixes. For example, `gpt-4.1`, `gpt-5-codex`, and `openai/gpt-5` qualify; `gpt-oss-120b`, `o3`, DeepSeek models, and custom deployment names do not. Selection strings and Host-logical aliases do not determine eligibility. This is a conservative naming policy, not endpoint capability detection, and is independent of Chat Completions versus Responses protocol selection. A GPT-compatible gateway may still reject the field.

An explicit effective `extra_headers` entry wins case-insensitively, so `X-Session-ID` and `x-session-id` are the same override key. An explicit effective `openai_prompt_cache_key` also wins. The Capability does not mutate caller settings or header mappings, does not add transient run IDs, and applies to concrete, run-resolved, and inferred Models on both streaming and non-streaming paths. The selected Pydantic provider adapter remains responsible for consuming settings it recognizes: non-OpenAI adapters ignore the OpenAI-prefixed value, while an OpenAI or OpenAI-compatible adapter may render it as `prompt_cache_key`.

`session_affinity_header` is the sole Builder gateway-affinity selection. The old `x_session_id_enabled` argument is removed and `A13N_HARNESS_MODEL_REQUEST_X_SESSION_ID_ENABLED` is ignored. Select `session_affinity_header="x-session-id"` explicitly to use that header. Captured Model recipes cannot inherit ambient gateway policy.

`openai_prompt_cache_key_enabled: bool | None = None` independently defaults to true. An explicit boolean overrides `A13N_HARNESS_MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED` without reading it. The environment accepts `1`, `true`, `yes`, or `on` and `0`, `false`, `no`, or `off`, case-insensitively without surrounding whitespace; other consulted values fail construction. Non-boolean, non-`None` overrides also fail. Builders snapshot both policies once for the entire executable graph. Disabling a default does not remove explicit native settings or change the other policy.

These switches do not prohibit provider-native affinity behavior. In particular, the Codex adapter can still derive its own cache key when Harness injection is disabled. When Harness injection applies, its Thread-derived value takes precedence over the adapter's native default.

The stable Thread ID gives continuations one correlation and cache-affinity value while keeping independent roots, children, siblings, and forks separate. `RequestHeadersModel` remains the copy-on-write native wrapper for header defaults and does not discover Thread metadata. Hosts with per-connection policies bind it using `derive_model_affinity_id(ModelResolutionContext.deps.thread_id)` at resolution or their request boundary, leaving Builder-wide gateway injection disabled. Harness UI captures the field in each immutable Model recipe; Service rereads it with the live Provider before each attempt. Neither Host inherits the legacy environment switch. Absent fields, including in old configurations, disable gateway affinity; restoring the old behavior requires an explicit `x-session-id` configuration. Codex's native affinity is bound explicitly through `CodexRequestModel(thread_id=...)`, independently of this gateway field.

### Settings and Profile

Pydantic AI retains the complete layering:

- `ModelSettings` expresses request intent and tuning;
- native Model/provider settings merge under upstream rules;
- `Model.profile` and provider adapters own provider compatibility and rendering facts;
- Harness `AgentSpec.model_characteristics` owns explicit Harness lifecycle and feature characteristics that must be stable across providers, including native image, video, and audio understanding;
- [Model construction](03-agent-definition-and-build.md#agentdefinition) applies an explicit `media_profile` to the inner native Model so adapters and Capabilities use the same file-input profile;
- the Harness projects an explicit `model_characteristics.context_window_tokens` onto the final Model's native `context_window` profile fact so all Capabilities observe one effective window;
- Capabilities own reusable Agent-loop behavior.

The context-window projection is a narrow native Model wrapper applied consistently to a concrete definition Model, a `RunModelResolver` result, or a Harness-inferred Model. It preserves the wrapped provider profile and behavior and maps only Harness `context_window_tokens` to native `context_window`. An explicit Harness value wins over a conflicting provider profile because it is managed definition policy; without that value, the original native profile is unchanged. The resulting `Model.context_window` and `Model.profile.context_window` agree, allowing external Pydantic AI Capabilities and first-party Harness Capabilities to share the upstream abstraction. This is interoperability projection, not a claim that the selected provider route supports a larger window; authoring remains responsible for selecting a compatible route.

Native `openai_include_unmapped_response_data=True` is an opt-in `OpenAIChatModel` setting for Chat Completions-compatible adapters. The native response stores unmapped data in `provider_details["unmapped"]`, with streamed data under `unmapped["chunks"]`. The ordinary message codec retains it across state export/import, and the adapter excludes it from later provider requests. This is diagnostic response metadata, not a new Harness event, telemetry field, or display surface. Its contents may be sensitive; provider-history repair may remove it with other provider-native state. Responses API behavior remains adapter-owned.

For common authoring choices, the Harness exports two parallel synchronous input convenience layers. They preserve the existing separation between Harness lifecycle characteristics and native provider request settings:

```python
type ModelCharacteristicsTransform = Callable[[HarnessModelCharacteristics], HarnessModelCharacteristics]
type ModelSettingsTransform = Callable[[ModelSettings], ModelSettings]


@dataclass(frozen=True, slots=True)
class ModelCharacteristicsAlias:
    key: str
    provider: str
    transform: ModelCharacteristicsTransform


@dataclass(frozen=True, slots=True)
class ModelSettingsAlias:
    key: str
    provider: str
    transform: ModelSettingsTransform


class ModelCharacteristicsAliasCatalog(Mapping[str, ModelCharacteristicsAlias]): ...

class ModelSettingsAliasCatalog(Mapping[str, ModelSettingsAlias]): ...


def get_model_characteristics_alias_catalog() -> ModelCharacteristicsAliasCatalog: ...

def get_model_settings_alias_catalog() -> ModelSettingsAliasCatalog: ...


def resolve_model_characteristics(
    model: str,
    *,
    aliases: Sequence[str] = (),
    overrides: HarnessModelCharacteristics | None = None,
    catalog: ModelCharacteristicsAliasCatalog | None = None,
) -> HarnessModelCharacteristics | None: ...


def resolve_model_settings(
    model: str,
    *,
    aliases: Sequence[str] = (),
    overrides: ModelSettings | None = None,
    catalog: ModelSettingsAliasCatalog | None = None,
) -> ModelSettings: ...
```

The release-pinned default characteristics catalog is deliberately small:

| Alias                    | Concrete `HarnessModelCharacteristics` effect |
| ------------------------ | --------------------------------------------- |
| `anthropic:context-200k` | `context_window_tokens=200_000`               |
| `anthropic:context-400k` | `context_window_tokens=400_000`               |
| `anthropic:context-1m`   | `context_window_tokens=1_000_000`             |

These context values are Harness lifecycle budgets used for proactive summarization and automatic compaction policy. The resolved value is projected into the effective native profile, but it does not select a provider context variant, add a beta header, change native `ModelSettings`, or widen the selected model's actual capability. The authoring integration remains responsible for choosing a compatible model and provider route.

The release-pinned default settings catalog contains:

| Alias                            | Concrete `ModelSettings` effect                                               |
| -------------------------------- | ----------------------------------------------------------------------------- |
| `anthropic:interleaved-thinking` | `anthropic_thinking={"type": "adaptive"}`                                     |
| `anthropic:thinking-disabled`    | `anthropic_thinking={"type": "disabled"}` and no inherited `anthropic_effort` |
| `anthropic:max-output-32k`       | `max_tokens=32_768`                                                           |
| `anthropic:max-output-64k`       | `max_tokens=65_536`                                                           |
| `anthropic:max-output-128k`      | `max_tokens=131_072`                                                          |

Adaptive thinking is the current Anthropic request form that enables interleaved thinking on supporting models. The alias does not force effort, token limits, prompt caching, beta headers, or an `anthropic_cm` value. The disabled transform removes an earlier `anthropic_effort`; an explicit concrete override supplied afterward remains authoritative. A max-output alias is only an explicit native request limit. It does not claim that every Anthropic model accepts that value, and the selected Model/provider remains responsible for compatibility validation.

Resolution follows these rules:

1. A non-empty alias sequence requires a provider-qualified model string. Direct `anthropic:model` and explicit gateway `gateway@anthropic:model` forms are compatible with the initial aliases; a Host-logical model ID is not, because its provider integration must be selected first.
2. Alias transforms apply synchronously in declaration order to a detached value in their own plane. Unknown aliases, provider mismatch, malformed model references, or transforms returning the wrong concrete type fail immediately.
3. Concrete `overrides` are copied and applied last. Settings overrides shallowly update the native settings dictionary. Characteristics overrides replace only fields explicitly set by the caller. Neither resolver mutates caller values, infers provider defaults, or validates whether a particular model version supports the selected budget or request setting.
4. `resolve_model_characteristics()` returns `None` when neither aliases nor overrides supply characteristics; otherwise it returns concrete `HarnessModelCharacteristics`. `resolve_model_settings()` always returns concrete native `ModelSettings`, including an empty dictionary when no input is supplied.
5. Callers place the concrete results in `AgentSpec.model_characteristics` and native `AgentSpec.model_settings`, pass them through ordinary Pydantic construction, or persist them under Host-owned concrete schemas. Alias names never enter `AgentSpec`, `AgentDefinition`, `HarnessBuilder`, `RunBindings`, `HarnessState`, a Host revision, or a worker reconstruction record.
6. A Host may construct immutable catalogs containing additional deployment-specific aliases, but resolves them only at its authoring or integration input boundary. Durable and process-local core contracts still contain concrete values. The Harness catalogs have no inheritance, dynamic discovery, environment loading, pricing coupling, or provider registry role.

The Harness does not serialize `ModelProfile`, merge arbitrary profile keys, copy provider settings into a Host schema, or translate `AgentSpec` field by field. The one context-window overlay preserves the native profile and projects an already resolved Harness fact at process-local Model construction. Explicit `HarnessModelCharacteristics.capabilities` remain independent Harness facts and never derive from profile keys or a model name. A hosted model integration may retain durable gateway and provider configuration and use Harness `infer_model()` as its shared construction boundary. It supplies a Host-owned gateway provider factory or ordinary provider factory, composes required patches, and returns the native Model directly or through `RunModelResolver`.

A model gateway integration remains explicit model construction, not another Capability or an ambient inference registry. It may select OAuth or WebSocket transport, attach provider profiles and bounded retry configuration, and reuse a Host-owned async client through its provider factory or patches. Harness-owned compatibility normalization and `RequestHeadersModel` provide the shared behavior that embedded applications, Harness UI, and a13n Service would otherwise duplicate. The integration still owns credential handling, client lifecycle, provider compatibility, and route authorization; the Harness does not infer those facts from process environment.

## Thread Affinity

One independently advancing Pydantic message history is one Thread. `HarnessState.thread_id` is its provider-neutral stable identity, and every fresh `AgentContext` restores that ID from the selected State. A trusted Host may select the initial value through `HarnessState.new(thread_id=...)`; otherwise Harness generates one. The root, every inline child's nested State, every Host-managed child's State, and every explicit `HarnessState.fork(...)` therefore have separate Threads even when a Host groups them under one workload instance, Session, or trace. [Harness Observation](19-observation-model.md#pydantic-ai-fields) also uses this value as Pydantic `conversation_id`, but telemetry correlation never changes the affinity rules in this section.

The mandatory final request Capability maps `AgentContext.thread_id` to the default request-correlation header and OpenAI prompt-cache setting described above. A selected model integration may explicitly override either value with a provider-required derivation or add other provider-specific routing, session, or thread settings. Rendered provider values remain integration details rather than additional Harness fields or a portable wire schema.

The mapping follows these rules:

1. Distinct independently advancing message histories have distinct `thread_id` values and receive distinct provider model-session and prompt-cache affinity. A child never inherits its parent's value, and sibling children never share one merely because they have the same definition, `AgentInstanceRef`, Session, Host durable run, or Environment.
2. A continuation selected from the same `HarnessState` preserves the exact ID across fresh Harness runs, worker replacement, and reconstructed model resolvers. Every internal `ModelAttempt` in one logical run uses the same ID.
3. A transient Harness `run_id`, model-attempt ID, tool-call ID, `AgentInstanceRef`, or Host `session_id` is not the affinity source. Those values rotate independently or group histories under other policy domains.
4. The final request Capability derives its enabled defaults from the stable ID for every concrete, resolved, or inferred Model. A fresh `RunModelResolver` may read the same ID from `ModelResolutionContext.deps` when its provider requires an explicit namespaced override or additional affinity state. A Host selects the ID only while constructing new or forked State; fresh bindings cannot replace it. A provider that needs an additional opaque non-derivable continuation selector keeps it in the Host's provider-specific envelope associated with the matching State.
5. `HarnessState` stores the provider-neutral ID, messages, and portable continuation data, but no provider session, route, credential, or rendered prompt-cache key. `AgentContextState` and subagent projections do not duplicate the ID; an inline nested child `HarnessState` or an independently Host-owned child Thread carries its own.
6. `HarnessState.fork(thread_id=...)` copies portable message and Capability continuation data under a distinct Host-selected ID and resets `environment_states` to empty; omission derives a fresh ID. Shell-process references have already expired with their source Run, and no process mapping is copied in Harness state. Async subagent authority remains Host-owned under the fork's new identity. Ordinary state copies, serialization, checkpoint selection, and export preserve the ID. A mismatched continuation binding fails instead of silently retargeting State.
7. The ID and derived affinity improve provider cache locality and best-effort continuation or retry behavior. They grant no authority, do not select a checkpoint, and cannot make an interrupted request or side effect exactly once.

A concrete build-time Model remains valid for embedded use because the automatic defaults are request-dynamic rather than Model defaults. One reusable executable therefore receives each active State's Thread affinity without sharing one static cache or session value across independent histories. Trusted composition may explicitly override a default with a provider-required derivation, but the resulting value must preserve the Thread isolation above.

## Media URL and File Understanding

`read_media_url(url, instructions=None, media_type=None)` reads direct HTTP(S) image, video, and audio resources. The builder-owned `VideoUrlCapability` exposes this single URL tool when at least one media kind has native support or a configured understanding provider, or native YouTube is usable. Its description lists only those kinds. Local Environment paths remain the responsibility of `view`.

Both tools use native-first dispatch: native `BinaryContent` requires an explicit matching `image_understanding`, `video_understanding`, or `audio_understanding` capability. For audio, the active Model's profile must also admit the normalized MIME type. Otherwise the configured understanding provider receives detached bounded bytes and returns text. The Agent-backed audio reader checks that it differs from the serving model and accepts the MIME type. File view recognizes PNG, JPEG (`.jpg`, `.jpeg`), WebP, GIF, AVIF, BMP, TIFF (`.tif`, `.tiff`), HEIC, and HEIF by extension for image dispatch. Focused instructions reach both paths. Native support is not inferred from a model name. Native request failures do not trigger auxiliary inference. Missing fallback returns `media_understanding_unavailable`.

The existing `RunBindings.file_media_understanding` collaborator serves both files and URLs. An explicit provider takes precedence over ambient defaults, with no ambient retry after failure. Without an explicit provider, the corresponding `A13N_HARNESS_{IMAGE,VIDEO,AUDIO}_UNDERSTANDING_MODEL` and optional `_SETTINGS` configure a lazily constructed Agent for that kind only. The optional `MediaUnderstandingAvailability.supports(kind)` protocol reports per-kind availability without resolving models or credentials. Built-in providers implement it. Existing understand-only custom providers remain usable by `view`; they must implement discovery to advertise URL fallback. Discovery of one kind never implies support for another.

Auxiliary work uses the receiving model's settings and input preparation, not unsupported primary-model budgets. Model usage and custom receipts are attributed to the calling tool and tool-call ID: `files.media_understanding` / `filesystem.view` for files, `media.url_understanding` / `media.read_video_url` for URLs. Known usage survives errors. Provider errors remain bounded structured tool failures; cancellation and Harness admission or usage-limit failures propagate.

URLs must be audience-safe HTTP(S), without credentials or fragments. Direct acquisition validates the source and every redirect before I/O using Run hostname policy and the shared endpoint policy. At most five redirects are followed, HTTPS cannot downgrade to HTTP, and redirects into YouTube are rejected. A 120-second operation deadline covers endpoint authorization, all redirect hops, and body consumption, alongside the HTTP client's 30-second I/O timeout. The client honours operator TLS configuration and closes responses and the client on success, failure, or cancellation. The optional media endpoint policy is available independently of the Web capability. Direct connections use the shared [outbound endpoint policy](22-provider-subsystem.md#outbound-endpoint-policy). Native `FileUrl` inputs with `force_download="allow-local"` are refused before SDK dispatch under `private_network_access: deny`.

Response Content-Type determines the media kind. For absent or generic binary Content-Type, explicit MIME or the final URL extension supplies the type. Non-media responses and empty bodies fail. Content-Length preflight and streamed body bounds limit original images to 100 MiB and original audio/video to 16 MiB. Native video URL acquisition and native audio acquisition in both tools also enforce the serving Model's raw-byte budget for the respective kind. Reader-bound audio and video use the source bound independently. Audio size failures report the byte limit and suggest optional preparation when shell or media tools are available. MIME, size, HTTP, network-policy, and timeout failures are structured tool failures. Bytes remain in memory; acquisition does not create Environment files, extract frames, compress video, upload media, or delegate arbitrary URL downloading to an SDK.

The model-facing name `read_media_url` replaces `read_video_url`; the public Toolset is `MediaUrlToolset`. The stable policy identity remains `media.read_video_url`, governing all three media kinds, so existing deny, ask, and review rules remain authoritative. Only one tool is registered. Hosts must finish or close pending calls under the old name before upgrading: pending old-name calls cannot resume against the new surface. Source text and focused instructions accompany native input; presentation annotations stay out of vendor metadata. Pasted links remain text until a tool call. The removed optional Media Capability, `read_media`, and `RunBindings.media_reader` remain absent.

## File Understanding

With `AgentSpec.file_understanding` enabled, each ordinary or streaming attempt checks the serving Model's native file-input profile after content, audio, video, and image filtering. Only an explicit false support flag or an explicit media-type set excluding the input triggers substitution. An unavailable profile leaves content intact. The projection covers binary content in user prompts and top-level ordinary tool returns; it retains part shape, provenance, and canonical history.

Unsupported text is decoded as UTF-8 and inlined as up to 64 KiB of untrusted text. Unsupported images (up to 100 MiB of source bytes), PDF, audio, and video (each up to 16 MiB, subject to video policy) use the existing `RunBindings.file_media_understanding` collaborator. Standalone embedders can configure the PDF reader with `A13N_HARNESS_DOCUMENT_UNDERSTANDING_MODEL` and optional `A13N_HARNESS_DOCUMENT_UNDERSTANDING_MODEL_SETTINGS`. PDF readers do not extend either the `view` or `read_media_url` tool's media dispatch.

The attempt describes at most four distinct media files by default, prioritizing recent messages, and emits up to 16,384 description characters as untrusted content. Successful descriptions are reused within the Run by content hash, media type, and kind. The Agent-backed reader skips the serving model and readers that explicitly reject the input. A failed description yields a fixed unavailable note and is eligible for another attempt; cancellation, authorization failures, and usage limits retain their Run semantics. Reader calls share the Run's usage ledger and model-call check. This path does not run in compaction summaries or on the auxiliary readers themselves, download URLs, or transcode audio or video.

## Audio Inputs

Every built Agent uses one builder-owned `VideoUrlCapability` for the read-media URL tool and request-only audio and video projection. It applies the same projection during ordinary dispatch, streaming, and compaction summaries. Compaction summaries do not dispatch file-understanding readers.

The native audio MIME matrix is `audio/wav`, `audio/mpeg`, `audio/ogg`, `audio/flac`, `audio/aiff`, `audio/aac`, `audio/mp4`, and `audio/webm`. Admission and acquisition normalize MIME casing, parameters, and the common aliases `audio/x-wav`, `audio/mp3`, `audio/x-aiff`, `audio/x-flac`, and `audio/x-m4a`. File view recognizes AAC (`.aac`), AIFF (`.aif`, `.aiff`), Ogg audio (`.ogg`, `.oga`), and audio-only WebM (`.weba`), alongside `.wav`, `.mp3`, `.flac`, and `.m4a`. `.webm` denotes video for file view.

For each attempt, inline `BinaryContent` normally requires `audio_understanding` and a format the active Model's profile does not reject. With File Understanding enabled, the attempt profile governs admission: it leaves compatible audio eligible for the inline budget even when Harness characteristics omit `audio_understanding`, and passes explicitly rejected formats to the reader without spending the native budget. An attempt without File Understanding replaces unsupported inline audio with an `audio_input_unsupported` notice. An `AudioUrl` becomes a bounded notice without the original URL: direct HTTP(S) can be acquired with `read_media_url`; other schemes use a local file or trusted `UploadedFile`. `UploadedFile` audio remains provider-owned outside inline budgets and inline payload recovery.

`AudioInputPolicy.max_audio_bytes` defaults to 10 MiB Base64-after per file and in aggregate. For raw size `n`, the encoded size is `4 * ((n + 2) // 3)`; the raw acquisition ceiling is `(budget // 4) * 3`. Inline audio consumes the budget from newest message to oldest, in encounter order within each message. Oversized files and items that do not fit the remaining budget become `audio_input_too_large` notices, with no partial bytes charged or sent. Harness does not trim, transcode, or split audio.

The projection covers user prompts and scalar or top-level list/tuple ordinary tool returns, including supplemental media returned through CodeAct. It preserves annotations, tool-call identity, and sequence shape, and does not reinterpret nested JSON or provider-native tool returns. Inline request envelopes are detached from canonical history, sharing immutable media bytes.

## Video Inputs

`video_understanding` declares binary video input. `model_characteristics.url_input.video` declares native video URL subtypes, currently only `youtube`. URL support describes the selected model and transport together, independently of binary modalities.

A YouTube link classified by native `VideoUrl.is_youtube` requires explicit `url_input.video: [youtube]` and unrestricted Run hostname policy. It remains a native `VideoUrl` with `force_download=False`. Unsupported or restricted YouTube input is rejected, never downloaded or sent to an auxiliary model. A YouTube-only model under restrictive hostname policy exposes no URL tool unless another media kind is available. Tool descriptions and packaged guidance include YouTube only when usable.

`VideoInputPolicy.max_video_bytes` is a positive Base64-after byte budget, defaulting to 10 MiB (`10 * 1024 * 1024`). The same budget applies to one video and the aggregate of inline videos in a model request, including `view` results and directly supplied binary input. It is Harness policy, not a provider's hard request limit. For `n` raw bytes, encoded size is `4 * ((n + 2) // 3)`; acquisition bounds raw bytes by `(budget // 4) * 3` without allocating Base64. Content-Length preflight and streamed response bounds reject oversized resources before attachment. Download oversize, MIME, HTTP status, denied redirects, and timeout failures are structured tool failures, not Model payload errors.

The mandatory per-attempt request projection scans `UserPromptPart` and ordinary `ToolReturnPart` scalar or top-level list/tuple content. It retains inline videos in encounter order while their cumulative encoded bytes fit the budget, replacing excess input with bounded explanatory text. Incompatible binary video also receives a bounded notice unless file understanding is enabled for the attempt, in which case it remains eligible for a reader. Non-YouTube `VideoUrl` values are replaced with instructions to use `read_media_url`, rather than allowing an adapter's unbounded implicit download. Other content, sequence shape, tool-call identity, native metadata, and application annotations remain intact; nested JSON and provider-native returns are not reinterpreted. Supported native YouTube URLs stay unchanged. Inline binary video always receives detached request envelopes, even when unchanged, because exact-error self-healing mutates its input. Immutable bytes are shared, not re-encoded or copied. Text / supported-YouTube-only requests need no history copy.

Ordinary and streaming dispatch share the projection. Provider 413 or an exact recognized payload-size rejection may still occur because the complete request includes other content and framing. Self-healing replaces inline images, audio, and videos with explicit reminders and replays once when repair changes content. Native URLs, uploaded references, and documents remain unchanged. Unrelated errors, opt-outs, no-op repairs, second failures, and already-yielded streams do not trigger a replay. Each physical replay remains subject to ordinary request admission and usage accounting. Projection and replay never modify canonical messages, saved state, source bytes, or original input annotations.

## Request and History Filters

Filter Capabilities are the narrow family of copy-on-write transformations applied to native Pydantic messages at the public model-request boundary. They do not form a second pipeline API, model profile, retry framework, or authority plane. Each Filter owns one request/history invariant and composes through ordinary Pydantic Capability ordering.

Pydantic supplies `before_model_request` with a separate message-list snapshot inside the `wrap_model_request` handler. Returning replacement messages changes the outgoing request, not canonical history. A history Filter, compaction, handoff, or the model-context coordinator explicitly replaces `RunContext.messages` when committing a durable transformation and returns the corresponding `ModelRequestContext`. Model/settings compatibility and image/audio/video transport projections remain request-only and run after ordinary model selection and committed history preparation. Host checkpoints read canonical history after that preparation, never the lossy transport projection. Integration tests cover repeated tool rounds, state export/resume, composed Filters, and native before-hook model selection.

`MessageIntegrityFilterCapability` is mandatory and innermost. For ordinary function tools, a `ToolReturnPart`, including `outcome="retried"`, or a legacy tool-specific `RetryPromptPart` is retained only when its call ID belongs to the most recent `ModelResponse` and has not already received a result. A model-level `RetryFeedbackPart` or legacy model-level retry prompt abandons that response's pending function calls. Orphan and duplicate results are removed while the active final `ModelRequest` envelope is preserved. Provider-native call/return rendering and validation remain with the native Model adapter; interrupted-response repair remains with Harness state recovery.

`ContentFilterCapability` is an optional definition-selected request filter for native multimodal content. It inspects both `UserPromptPart` and ordinary `ToolReturnPart` content because user input and native function tools can introduce the same Pydantic AI content types. Its frozen configuration explicitly declares the accepted media families and finite request limits:

```python
class ContentFilterConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True)

    accepted_media: frozenset[Literal[
        "image", "audio", "video", "document", "uploaded_file"
    ]]
    max_media_items: int
    max_binary_bytes: int
```

The configuration is compatibility policy selected by trusted embedding code, not a second `ModelProfile`, provider capability registry, or inference from a model name. A dynamic `RunModelResolver` that routes among incompatible media surfaces selects an Agent definition or trusted policy valid for that route; model content never widens the policy.

The Content Filter preserves accepted native Pydantic values. It classifies `BinaryContent` by canonical media type, treats image/audio/video/document URLs and `UploadedFile` as their native families, rejects credential-bearing URLs, and enforces aggregate item and inline-binary byte limits before provider serialization. An unsupported, unsafe, or over-limit item is replaced in place by one bounded explanatory text value; non-media content, tool-call identity, and request ordering remain unchanged. Replacements in `UserPromptPart` use native `TextContent`; the canonical annotation for the replaced slot retains its display visibility, source identity, and opaque application references. Ordinary `ToolReturnPart` replacements remain string values. Scalar content remains scalar for a one-to-one replacement, while list and tuple shapes retain their sequence shape. This filter does not upload, fetch, decode, compress, spill, or persist content and grants no authority.

Provider adapters receive only native content and provider-specific media options. Presentation annotations remain in Harness-owned canonical request metadata, outside media `vendor_metadata`; Google requests, streams, and request-time token counting use the native adapter without a Harness metadata sanitizer.

`ImageFilterCapability` is installed by default through the selected model's `HarnessModelCharacteristics.image_input`. It prepares images after committed model-context projection for each ordinary or streaming model attempt, including the candidate selected by `ModelFallback`. Compaction summary requests prepare images for their own resolved model. Outgoing envelopes are detached even when the image is unchanged; canonical messages, original input bytes, application provenance, and checkpoints stay intact. Image preparation does not acquire files or fetch URLs.

```python
class ImageInputPolicy(BaseModel):
    model_config = ConfigDict(frozen=True)

    split_large_images: bool = True
    image_split_max_height: int = 4096
    image_split_overlap: int = 50
    max_image_bytes: int = 5 * 1024 * 1024
    max_image_dimension: int = 8000
    max_images: int = 20
    image_retention_ratio: float = 0.6
    support_gif: bool = True
```

Binary preparation validates the decoded raster format and pixels off the event loop, up to 80 million source pixels. The decoder admits PNG, JPEG (including MPO), WebP, GIF, AVIF, BMP, TIFF, and HEIF. A decoded HEIF image uses `image/heic` unless its declared type is `image/heif`. Non-raster and corrupt inputs are replaced with explanatory text.

A static image that already fits the policy and the attempt's `ModelProfile.supported_image_media_types` keeps its bytes unchanged unless EXIF orientation needs normalization. Re-encoding applies orientation and strips source metadata. JPEG, HEIC, HEIF, and AVIF prefer JPEG at quality 90; other formats prefer PNG for conversion. Each falls back to the other format if the profile only accepts that format. If neither target is declared, the valid image stays intact for the model or fallback to handle. When the profile is unavailable, does not declare supported image media types, or explicitly disallows images, only the local image policy applies.

A split preserves full-width spatial coverage in ordered vertical segments with the configured overlap. Segments use distinct identifiers. One-to-one re-encoding preserves the native subtype, any explicit identifier, vendor metadata, and prompt provenance. A whole image that exceeds the byte or dimension limit uses JPEG compression when the attempt accepts JPEG. A segment or conversion that prefers PNG keeps the lossless encoding if it fits; otherwise it switches to JPEG before reducing resolution when JPEG is accepted. PNG-only attempts compress as PNG. Compression resizes proportionally; PNG preserves transparency and JPEG composites it onto white. The byte limit applies to base64-encoded payload bytes, with a raw budget of `(max_image_bytes // 4) * 3`; zero disables the byte limit, and `max_image_dimension=0` disables dimension-based resizing.

Tool screenshots with actionable coordinates carry capture-local geometry in native tool-return metadata. The filter associates a capture with its image even when multiple tools return content in the same request. Pixel-mode `computer_observe` preserves the capture geometry: no resize, rotation, or split. It may re-encode at the same dimensions; if the byte or dimension limit still fails, the request contains a bounded reminder to recapture with a smaller `max_dimension`. A browser screenshot with a visual action reference retains the full frame and may resize proportionally or convert formats, but cannot split or rotate. Re-encoding an actionable screenshot removes any orientation tag without applying it. Observation-only browser screenshots use the ordinary image policy.

Animated and multipage images retain all frames or pages, including when their format is absent from the model profile. They bypass splitting and conversion. The byte limit applies to the original file, and the dimensions and pixel limit apply to the image canvas and individually sized pages exposed by the decoder. Inputs that exceed those limits are replaced by explanatory text. Static images that cannot be prepared within the configured limits are also replaced when a target format can be selected.

With duplicate image references off, the policy limits images across request messages, parts, and content items by replacing the oldest images with explanatory text in batches. `max_images` defaults to 20 as a conservative request-size compromise, not a provider capability limit. `image_retention_ratio` is in `(0, 1]`, defaults to `0.6`, and sets the first-overflow retained count to `ceil(max_images * image_retention_ratio)`. The batch size is `max_images - retained_count + 1`. For a prepared history with `N > max_images`, the policy removes the smallest whole number of batches that brings the remaining count within the maximum. With defaults, 21 images retain the newest 12; histories of 22 through 29 images retain 13 through 20 with the same oldest-image boundary; 30 images retain the newest 12 again. A ratio of `1` retains the sliding-window behavior. Segments count as individual images; corrupted or unpreparable inputs do not consume the count. `max_images=0` removes all image input. Finally, `support_gif=False` replaces binary GIFs with a compatibility explanation.

Binary image preparation may reuse bounded, ephemeral results within one logical Run, including its tool rounds and nested compaction requests. Reuse depends on source bytes, media type, native subtype, selected policy, screenshot geometry, and the attempt's effective format constraint. Entries retain prepared bytes and segment digests independent of source identifiers and vendor metadata. Each outgoing request receives detached native envelopes with the current item's explicit identifier (or one derived from the prepared bytes), its vendor metadata, and one-based segment identifiers derived from the current source identifier for splits. Entries absent from the current history are released. Separate Runs, including restored continuations and concurrent Runs of one Agent definition, own independent caches. Cached preparation never becomes canonical history or durable state, and cache admission does not change image counting or eviction results.

With references off, batch boundaries are derived from the complete prepared request history and selected policy. Repeating or reconstructing the same request produces the same projection without a durable eviction cursor. Appending images keeps earlier replacements stable until the next batch boundary; compaction or history replacement establishes a new sequence. Projection detaches message and part envelopes for exact-error recovery and copies native image metadata, while sharing unrelated read-only payloads instead of recursively copying the full history. Native `ImageUrl` values participate in counting but are not fetched, decoded, split, compressed, or classified by URL suffix. Other media and Model response files remain unchanged.

Both native user-content sequences and ordinary tool-return scalar or top-level list media participate in this image projection. Arbitrary nested tool JSON and tuple-valued tool data are not reinterpreted as provider image files. Scalar tool content becomes a list for a one-to-many split or when an anchor tag precedes its image; a duplicate reminder stays scalar. Existing user list/tuple and tool list shapes are retained. The image policy is trusted target-model configuration rather than inferred provider characteristics or a new profile schema. It has no shared total-request byte budget and cannot guarantee acceptance by every gateway.

`AgentMediaUnderstandingProvider` selects the same default policy independently for its image target through its typed `image_input` constructor argument; a configuration replaces that policy and `None` disables it. It does not inherit the parent Agent's policy, and audio/video targets do not receive the image filter.

### Duplicate Image References

`AgentSpec.reference_duplicate_images` defaults to `False`. When enabled, each attempt processes the prepared history forward in message, part, and item order. An eligible binary image is identified by the ordered sequence of prepared media types and SHA-256 digests of segment bytes, plus the source image's vendor metadata. Metadata is compared as compact, key-sorted, UTF-8 JSON without non-finite values; absent metadata is distinct from an empty object. Identifiers do not participate in the comparison.

Only complete binary images qualify, including complete splits and multiframe images. URL images, images with a preparation failure or non-serializable metadata, GIFs scheduled for removal, and any image with a segment explicitly unsupported by the receiving model's native media profile are ineligible. The last rule leaves those images available for file understanding.

With `HarnessModelCharacteristics.image_input=None`, the builder disables preparation. An authored `ImageFilterCapability` defaults to `prepare_images=True` and uses `ImageInputPolicy()` when `configuration` is omitted or `None`. Set `prepare_images=False` with no policy to disable preparation; supplying a policy in that mode raises `ValueError`. When references are enabled without preparation, the filter compares raw bytes and normalized declared media types without raster decoding, transformation, count limits, or GIF removal.

The first eligible copy in the active window receives an `[image:img-N]` tag before its segments at its original position. The projection assigns increasing IDs as complete anchors enter the window. Later identical copies consume zero image slots and become `<system-reminder>Duplicate image omitted: identical to [image:img-N].</system-reminder>`. The reminder identifies the anchor by tag because a provider adapter can send the batch's tool-result text before its image attachments. A reference refreshes the anchor's recency without moving its pixels. Prompt anchor tags have a hidden `a13n.filter.image` annotation; retained image segments and replacement slots preserve the original prompt annotations.

On overflow, the active window evicts least-recently used images down to `ceil(max_images * image_retention_ratio)`. An anchor with duplicates is evicted as a group, including all of its segments and prior references, which render as the ordinary `max_images` reminder. A split image without duplicates may lose only its leading excess segments; the remainder cannot serve as an anchor. Revisiting an evicted image admits a new copy and cannot revive its earlier anchor. A zero limit removes all images before assigning tags. GIF removal still follows counting. The projection is recomputed from the history for every attempt and stores no cursor, references, or tags in canonical messages or checkpoints. [Oversized-request repair](#narrow-self-healing) removes generated anchor tags and replaces their references with the provider size-limit reminder when it drops inline pixels.

### Cold-Start Tool Results

`ColdStartFilterCapability` is installed by default through [AgentSpec cold-start configuration](03-agent-definition-and-build.md#agentdefinition). It can be configured or disabled there. After its configured idle interval since the latest `ModelResponse`, it shortens oversized string leaves in ordinary tool results strictly before that latest response. The shortened leaf, including its omission marker, fits within `max_string_chars`. If the marker needs more room, the filter reduces the configured head and tail proportionally. Those results have already been consumed by the model; the latest response and every later request, including pending tool results, remain exact. Structured dictionaries, lists, and tuples retain their shape and short hint fields; native media and non-string values remain unchanged. The filter does not spill content or replace explicit compaction.

A tool result with native `ToolReturnPart.metadata` containing `"a13n.cold-start": "preserve"` is exempt from this cold-start reduction. The marker is application metadata, not model-visible content or execution authority, and native history serialization preserves it across runs without consulting current mounts or skill selection. [Skill file views](09-context-and-memory.md#skills-and-discovery) produce this marker after successful reads. Untagged history retains ordinary trimming behavior; old results are not inferred or backfilled. The exemption neither bypasses the tool execution boundary's initial output limits and redaction nor prevents compaction or handoff from replacing history.

The tool execution boundary does not duplicate Filter behavior. It preserves native multimodal parts and owns oversized current function-tool text/JSON before message integration as specified by [Tool Execution](07-tool-execution.md#dispatch-retry-and-results). Conversely, Filter Capabilities never authorize a tool or spill its return.

Former global history processors resolve to one current owner:

| Behavior                                                                            | Owner                                                          |
| ----------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| Orphan and duplicate ordinary tool results                                          | Mandatory `MessageIntegrityFilterCapability`                   |
| Unsupported, unsafe, or over-limit request media                                    | Optional `ContentFilterCapability`                             |
| Request-only image format conversion, splitting, compression, count, and GIF policy | Model-characteristics-configured `ImageFilterCapability`       |
| Cold-cache reduction of already-consumed tool-result strings                        | AgentSpec-configured `ColdStartFilterCapability`               |
| Current tool-return redaction, bounds, and spill                                    | `ToolExecutionBoundaryCapability`                              |
| Runtime, file, Environment, handoff, working-state, and process notices             | Their focused context or Environment Capabilities              |
| Accepted live user or Agent messages                                                | Native enqueue plus Host delivery acceptance                   |
| Other media acquisition, transformation, or upload                                  | Optional Media Capability/provider integration                 |
| System instructions and provider request rendering                                  | `AgentSpec`, native Model profile, and provider adapter        |
| Exact provider-history rejection repair                                             | Default-on `SelfHealingModelCapability` and `SelfHealingModel` |
| Interrupted-history normalization and `ModelAttempt` recovery                       | Harness state recovery and `HarnessRunStream`                  |

Malformed current tool arguments, ordinary provider reasoning projection, and transport retry remain upstream Model/adapter/client concerns rather than generic Filters. An exact residual provider incompatibility uses `SelfHealingModelCapability` or another narrowly scoped compatibility Capability only when the native profile lacks the required public behavior.

## Narrow Self-Healing

`SelfHealingModelCapability` is a code-first Capability with stable ID `a13n.model.self-healing`. `HarnessBuilder` installs it by default for every built Agent, including inline children. `HarnessBuilder(self_healing_enabled=False)` disables automatic installation without removing an explicitly selected Capability or an explicitly wrapped `SelfHealingModel`. A Capability selected through the definition, a Host-authorized native Agent spec, or a trusted plugin contribution takes precedence over the automatic default, preserving its configured rules without installing a duplicate. Run bindings remain restricted to their documented runtime policy and MCP types.

The default also applies to compaction's nested request through the same Agent. Independent native auxiliary Agents for tool review and media understanding inherit Run observation and usage accounting, not the primary Agent's Capability tree; this builder option does not install self-healing on those Agents.

After native selection, including `ModelFallback` routing, the Capability wraps each serving Model exactly once in `SelfHealingModel` for that attempt. This covers concrete, run-resolved, and natively inferred Models through the native resolver chain. An existing `SelfHealingModel` anywhere in the native `WrapperModel.wrapped` chain is reused without replacing its rules or removing outer profile and usage wrappers.

`SelfHealingModelCapability` accepts an optional sequence of `ModelRecoveryRule` values. `None` selects the built-in rules; an explicit empty sequence selects no rules. `SelfHealingModel` has the same rule semantics and preserves the native Model interface and profile.

For one non-streaming request, the wrapper:

1. calls the wrapped Model;
2. on an exception, finds the first exact configured recovery rule that matches;
3. mutates the supplied in-memory message objects through that rule;
4. retries the request once only when the repair changed at least one value;
5. otherwise re-raises the original exception.

For streaming, only stream establishment can replay. This boundary is the wrapped adapter yielding its stream, not the HTTP status or the first text token. A leading SSE error read by the adapter before it yields is eligible even after HTTP 200. An error after the adapter yields, including after Anthropic `message_start` with no text yet, propagates without this repair. Later interruptions are subject to the separate `ModelAttempt` recovery policy.

The retry uses the same Model, settings, and request parameters, and does not restart the Agent or re-execute tools. A second failure propagates without another repair or rollback. The wrapper writes no database or checkpoint. Shared message objects expose the mutation to live history and subsequent `HarnessState` exports; earlier snapshots remain unchanged. Request-only projections that detach response envelopes, including image projection, keep the mutation local to the projected request. Host checkpoint and terminal-save boundaries own persistence.

Default rules are narrow tested provider repairs:

| Rule                                 | Repair                                                                              |
| ------------------------------------ | ----------------------------------------------------------------------------------- |
| Oversized request payload            | Replace inline images, audio, and videos with explicit removal reminders            |
| Invalid provider item ID             | Remove provider-bound response IDs, metadata, reasoning state, and compaction parts |
| Incomplete Anthropic thinking        | Remove thinking parts                                                               |
| Invalid Anthropic thinking signature | Remove all thinking parts, including redacted thinking                              |
| Modified Anthropic thinking          | Remove thinking parts                                                               |
| Stale or unverifiable reasoning      | Remove thinking parts                                                               |

Provider-state removal also clears response `canonical_system` provenance. Request-side application `CompactionPart` summaries remain portable history and are preserved.

The `stale_reasoning` rule requires an explicit verification or decryption failure, a rejected input ID that expects a reasoning ID, or an explicit missing or invalid reasoning item, including an `rs_` item without its required following item. Gateway codes and Model names alone do not qualify. An explicit top-level input-item-limit rejection never triggers this rule.

The `anthropic_invalid_thinking_signature` rule matches explicit invalid-signature-in-thinking-block errors in a `ModelAPIError` message or body, including nested or JSON-serialized upstream errors. Matching is case-insensitive and accepts unquoted, backtick, single-quoted, and double-quoted `signature` and `thinking`. Existing block-first errors such as `thinking block has an invalid signature` and `thinking block signature is invalid`, including `redacted_thinking`, remain supported. HTTP status, gateway codes, and Model names alone do not trigger this rule; unrelated authentication signatures and thinking configuration errors remain failures.

Signature recovery removes every complete `ThinkingPart` from all supplied historical assistant messages, including `id="redacted_thinking"`. Native Anthropic serialization therefore omits both `thinking` and `redacted_thinking` blocks on retry. It preserves other content and order, response metadata, tool-call IDs, names and arguments, and completed tool results. This is lossy removal of old reasoning state, including later dependent thinking, rather than signature repair. It neither clears signatures in place nor converts reasoning to text. Current-request thinking settings remain enabled as configured; no `drop_block` support, extra beta header, or provider-specific field is required. Successful requests leave history unchanged; a matching error with no thinking to remove is re-raised without replay.

Oversized image/video reminders inserted into native user-prompt parts are `TextContent` with canonical slot annotations `display: false` and source ID `a13n.model.self-healing`, preserving opaque application references. They remain model-visible recovery instructions, not human-authored submissions. Ordinary user text in the same prompt is retained. Tool-return reminders remain tool content. Original media files and retained video history are unchanged; further inspection should use a smaller resource rather than repeatedly attaching the same oversized original.

The wrapper does not retry generic transport, rate-limit, tool, output-validation, or cancellation failures. Provider/client `RetryConfig` owns transport retry.

Custom `ModelRecoveryRule` values contain one exact matcher and one history repair function. Their safety is the caller's responsibility; the wrapper still permits at most one replay per request. Direct `SelfHealingModel` construction remains available for callers that already own one concrete Model. Applications that require the former opt-in behavior set `self_healing_enabled=False`; existing definitions and Host captures need no schema rewrite, but rebuilding them with the default builder enables these repairs. This is a behavioral compatibility change, not a new general retry policy.

## Input Item Limit Recovery

With context recovery enabled, `ContextRecoveryCapability` handles an explicit HTTP 400 rejection of the top-level `input` item count on the primary request before any output. Nested field errors, limits on other arrays, and token or context-window limits do not qualify. The same request step can retry once, without rerunning tools or delivering inputs again.

Recovery prunes superseded `a13n.runtime-context` and `a13n.handoff` overlays whose canonical content annotations match the text digest. It retains the newest verified overlay per source and key, semantic inputs, media, other context sources, complete tool pairs, and reasoning state. It preserves nonempty request boundaries and retries only if at least one whole user prompt part was removed. The pruned history is used for the retry and subsequent state exports; prior snapshots remain unchanged.

Compaction requests, provider-managed continuations, and exact boundaries with deferred results, suspended responses, or pending or retained tool calls are excluded. Recovery applies only to requests shared by the canonical history and the retry's input history, after any provider-native compaction boundary. If pruning cannot reduce the top-level item count safely or the retry is rejected, the provider error propagates without LLM compaction for this limit.

## ModelAttempt Recovery

`ModelRecoveryPolicy` owns recovery after an inner `ModelAttempt` fails at a recoverable model boundary. It is disabled by default.

```python
@dataclass(frozen=True, slots=True)
class ModelRecoveryPolicy:
    enabled: bool = False
    max_attempts: int = 5
    retry_output_limit: bool = True
    continuation_prompt: RunInputValue = DEFAULT_RECOVERY_PROMPT
    prompt_factory: RecoveryPromptFactory | None = None
    backoff_initial_seconds: float = 1.0
    backoff_max_seconds: float = 30.0
```

`max_attempts` bounds consecutive failed attempts, including the initial failed attempt, rather than the cumulative attempts in a logical Run. An accepted primary model response resets the budget and equal-jitter exponential backoff. Recovery requires explicit primary output truncation or a recognized transient failure at the primary model-request boundary; interrupted history alone does not authorize a retry. [Execution Context and Lifecycle](06-execution-context-and-lifecycle.md#model-attempt-recovery) owns the failure classification, budget reset, backoff, prompt-factory inputs, and cancellation rules.

Each retry uses normalized interrupted history and new semantic input while preserving one outer Harness run, context, Environment, plugin graph, and `RunUsage`. Each `ModelAttempt` receives a unique model-attempt ID.

Native context-window overflow is excluded from unchanged-input transient retry. Default-on [context recovery](09-context-and-memory.md#context-recovery) first attempts normal compaction after primary overflow. Only native overflow in both the primary request and applicable compaction permits lossy history reconstruction, at most once within the Host logical Run. The reconstruction's durable marker also detaches provider-side conversation and cached-content seeds so restored requests send the replacement history.

Provider-suspended continuation is not attempt recovery. Pydantic owns the public suspended message semantics; the Harness does not append a generic route pin or force a special hosted resolver contract.

## Stream Boundary

Pydantic `AgentStreamEvent` values are the source events. The Harness validates and observes each event at production, adds public Harness correlation, and assigns public sequence numbers at delivery. Plugin middleware wraps execution and results without transforming the event stream.

Events from a recoverable failed attempt remain visible. A later attempt continues the logical run but cannot retract earlier observations. Consumers therefore use the terminal result to determine the logical outcome rather than treating any intermediate model event as completion.

The Harness does not buffer events for replay, fan out consumers, or persist the event stream. It does retain the public part-finalization observations required to sanitize Pydantic's interrupted response: append-only partial text may remain explicitly interrupted, finalized thinking may remain with its signature, and unfinished thinking is excluded. It never presents an unfinished part as complete. [Harness State and Resume](10-snapshot-and-resume.md#interrupted-history-normalization) owns the exact continuation rules.

## Output Boundary

Pydantic `OutputSpec`, object `AgentSpec.output_schema`, output validators, output tools, and retry behavior own output production. The Harness fixes one business-output contract when `HarnessBuilder` constructs the reusable Agent; `run()` and `stream()` expose no per-run `output_type` override.

A recovered Run's `output` is the final native validated output, including for string-returning output functions. Partial text remains visible in history and the event stream; the Harness does not concatenate text segments or stitch JSON fragments into a business output. Explicit output-token truncation is never successful completion on its own, even when recovery is disabled.

Exactly one build-time source is valid:

1. **Code-first output.** `AgentDefinition.output_type` is a native `OutputSpec[OutputT]` and `AgentSpec.output_schema` is absent. Native Python types including `BaseModel`, dataclasses, `TypedDict`, constrained or annotated types, unions, output markers, and synchronous or asynchronous output functions preserve Pydantic semantics and the resulting `ExecutableAgent[OutputT]` type.
2. **Declarative object schema.** `AgentDefinition.output_type is None` and `AgentSpec.output_schema` contains a valid object JSON Schema. The Harness constructs native `StructuredDict` from that detached schema, so the provider-facing structured-output schema remains exact and the public executable/result type is `dict[str, JsonValue]`. A shared Pydantic after-validator enforces the detached schema using Draft 2020-12 instance validation, including required fields, types, and nested constraints, without coercing values. References may resolve within the supplied schema; validation never retrieves remote schemas. Validation errors consume the native output-retry budget.

Neither source silently defaults to text. Callers request text explicitly with `output_type=str`. Supplying both sources is ambiguous and fails with `output_contract_conflict`; supplying neither fails with `output_contract_missing`. Build-time JSON Schema and native Pydantic checks reject an invalid or non-object declarative schema.

A business output that directly or transitively includes `DeferredToolRequests` or a subclass through a parameterized collection, structured `BaseModel`/`RootModel`, dataclass or `TypedDict` field, union, `Annotated` value, PEP 695 type alias, output marker, or callable return type is rejected at definition construction; that native value is reserved as the Harness suspension control outcome. Completed candidate validation recursively enforces the same reservation across supported structured Python instances and built-in containers. At build time the Harness forms `[effective_business_output, DeferredToolRequests]` and supplies that complete contract once to `Agent.from_spec()`. Every `ModelAttempt` uses the built Agent contract without a run override, preserving suspension support, Agent-level output validators, and one stable output Toolset across recovery.

When the effective build-time business output can create one or more Pydantic output tools, the Harness adds one innermost structured-output compatibility Capability. Plain-text, prompted-output, and native-output definitions do not receive it. For tool-only and inferred structured output with output tools, the Capability wraps the provider-facing Model request. The wrapper sends `tool_choice="auto"` and a detached request-parameter copy with text output permitted. The Agent retains the original output contract and spends the configured output-retry budget locally. Function tools, including deferred approval tools, remain available beside output tools. Requests that already allow plain text alongside output tools keep their original Model settings and request parameters.

This compatibility behavior avoids forced-tool modes rejected by provider profiles without weakening the business-output boundary. It does not remove thinking settings, claim that every provider supports tools, or silently convert provider text into a successful structured result. A provider that cannot select an output tool still reaches the existing bounded output-validation failure path.

The Harness builds one matching process-local output adapter from the effective build-time contract, including return annotations of synchronous, `Awaitable`, and `Coroutine` output functions, and uses it to validate plugin-produced completed output and project completed output through `HarnessRunResult.output_json()`. Inline delegation and stream observation use this projection rather than inferring the output type from its runtime value. If Pydantic cannot generate a schema for an otherwise valid arbitrary process-local code-first return type, the adapter permits arbitrary types rather than rejecting the upstream output contract. Declarative output uses the same schema-derived `StructuredDict` adapter and instance validator as model output, so a plugin cannot bypass the declared constraints.

For a Run with deferred support, a Pydantic result whose output is `DeferredToolRequests` becomes a suspended Harness result rather than a completed business output. `.calls` and `.approvals` retain their native distinct meanings. The later Host or caller supplies the exact pending requests and matching Pydantic results through `DeferredToolResume` in a new logical run with prior state and fresh bindings. A Run with `deferred_tools_supported=False` resolves dynamic deferral as denied tool results inside the same loop; an unexpected terminal deferred output instead becomes a failed result with `code="deferred_tools_unsupported"`. Supported Host-managed children use the same native preprocessing; built-in inline execution disables deferred tools as defined in [Delegation and Subagents](11-delegation-and-subagents.md#host-owned-deferred-support).

Trusted plugins may replace the complete result candidate, including output, usage, and state. The Harness revalidates field combinations, output type, message suffix, and run correlation. It does not enforce state provenance or require state history to match the result message view.

## Native Image Generation

`NativeImageGenerationCapability` registers Pydantic AI's `ImageGenerationTool` and owns saving the generated images. It is one code-first Capability, not a standalone response-replacement feature, general image-generation API, or fallback framework. Native search and other provider tools remain independently composable through Pydantic AI Capabilities; the effective Model and provider own their support, request options, account access, and usage.

The Capability requires a Host-supplied asynchronous `NativeImageSaver`: a callable accepting `RunContext[AgentContext]` and the native image `FilePart`, returning a non-empty model-visible path or URL after saving succeeds. The Host owns storage authority, file naming, retention, retrieval, and any external publication. The saver is trusted process-local code and is not serialized into `AgentSpec` or continuation state. Tool options remain an ordinary native `ImageGenerationTool` instance.

For a completed model response, the Capability saves each final image and records a text reference in place of its binary file part before output validation and continuation capture. Image-only responses therefore satisfy a text output contract without an extra model request. Text, native tool-call/return metadata, and non-image parts retain their native semantics. Stream consumers receive references only after saving, never provisional image bytes. Interrupted or incomplete images are represented as unsaved rather than embedded in continuation history. Saving failures propagate through the ordinary failed-Run path; they do not produce a successful reference or automatically switch to another generation backend.

The Capability instructs the Model to present saved images in replies using Markdown image syntax with the exact saver-returned path or URL. This instruction does not publish a local file to the web or guarantee that a client can render it.

A saved reference is not an image attachment and does not make subsequent Models see the pixels automatically. A later Agent can read the referenced file through its authorized tools. Continuation persistence does not imply that the Host has retained the target forever. Model execution, file saving, and continuation publication are separate effects, not an atomic transaction; cancellation or failure may leave saved files whose references were not published.

## Failure Semantics

| Failure                                         | Outcome                                                                           |
| ----------------------------------------------- | --------------------------------------------------------------------------------- |
| Invalid immediate or factory input              | Typed input/run error before model work                                           |
| Invalid or uncorrelated deferred continuation   | Typed run/deferred error before new model or tool work                            |
| Binding raises or returns a non-Model           | `ModelResolutionError`                                                            |
| No binding for a string model                   | Resolve through Harness `infer_model()`                                           |
| Exact self-healing repair succeeds              | Replay the same request once                                                      |
| Exact repair does not match or changes nothing  | Propagate the original Model error                                                |
| Recoverable model interruption with budget      | Start another `ModelAttempt` after cancellation-aware backoff                     |
| Recovery budget exhausted                       | Failed result with `model_recovery_exhausted`                                     |
| Missing or conflicting build-time output source | `DefinitionError` before Agent construction                                       |
| Invalid declarative object JSON Schema          | `DefinitionError` retaining the native validation cause                           |
| Tool-only structured output request             | Provider receives auto tool choice; local output validation remains authoritative |
| Output validation retries exhausted             | No Harness `ModelAttempt` recovery                                                |
| Supported native deferred/HITL output           | Suspended result with native `DeferredToolRequests`                               |
| Unsupported Run terminal deferred output        | Failed result with `deferred_tools_unsupported`                                   |
| Invalid plugin-completed output                 | `PluginError(code="plugin_result_invalid")`                                       |

## Boundaries

| Concern                               | Owner                                                        |
| ------------------------------------- | ------------------------------------------------------------ |
| Native input, Model, profile, output  | Pydantic AI                                                  |
| Semantic input and thin resolution    | Harness                                                      |
| Thread identity and provider affinity | `HarnessState`, `AgentContext`, and model integration        |
| Exact one-shot history repair         | Selected `SelfHealingModelCapability` and `SelfHealingModel` |
| Interrupted `ModelAttempt` recovery   | Harness run coordinator                                      |
| Provider transport retry              | Provider/client and Pydantic AI                              |
| Official direct model facts           | Harness package catalog                                      |
| Hosted model availability and policy  | Host adapter                                                 |
| Durable deferred execution            | Host                                                         |

## Trade-offs

### Thin Resolver vs. a Model Framework

One always-installed `ResolveModelId` seam supports fresh hosted authority without changing embedded inference. Returning `None` when no binding exists preserves upstream behavior and avoids a second registry.

### One-shot Repair vs. Broad Automatic Replay

Exact repairs recover known provider-history incompatibilities with a bounded replay. General replay is unsafe after emitted output or side effects and therefore belongs to the separate attempt, provider, or Host layer.
