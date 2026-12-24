# Agent Stream Protocol Observation

## Design Position

`a13n-stream-protocol` is the shared process-local adapter from public Harness stream items to Agent User Interaction Protocol events. One `HarnessAguiObserver` converts the items for one Harness Run, uses standard AG-UI events where their semantics match directly, falls back to `CUSTOM` for every other public observation, applies an optional Host processor, and accumulates the resulting events in observation order. A fresh observer can atomically reconstruct that process-local state by folding a finite Host-supplied history of the same public source items before live observation continues.

The wire contract is AG-UI 1.0 using canonical camelCase standard fields and upstream content parts (omitting optional absent fields while retaining required values such as `CUSTOM.value: null`). Hosts retain their own transport and continuation APIs.

The package owns conversion, processing, and process-local accumulation only. A Host consumes each live Harness item once, routes each root stream to one stream observer (or a strictly single-Run source to one single-Run observer), and owns history retention, persistence, broadcast, filtering, compaction, and rendering.

## Boundaries

| Concern                                        | Owner                          | Relationship                                                                                             |
| ---------------------------------------------- | ------------------------------ | -------------------------------------------------------------------------------------------------------- |
| Model, tool, and provider event semantics      | Pydantic AI                    | The observer maps its public events without redefining their lifecycle                                   |
| Process-local event correlation and lifecycle  | Harness                        | Supplies ordered `HarnessEvent` and terminal `HarnessRunResultEvent` values with Thread and Run identity |
| Harness-to-AG-UI conversion                    | Agent Stream Protocol          | Uses standard AG-UI events where they apply directly and `CUSTOM` otherwise                              |
| Application visibility and filtering           | Host processor                 | May retain, replace declared content fields on, or drop each converted event                             |
| Process-local reconstruction and accumulation  | Agent Stream Protocol observer | Folds Host-supplied source history and retains post-processor events for one Run in observation order    |
| History retention, selection, and live cutover | Host                           | Supplies an exact finite source prefix and selects where subsequent live observation begins              |
| Persistence, event IDs, replay, and fan-out    | Host                           | Stores or delivers returned events under its own Session or Execution contract                           |
| HTTP, SSE, WebSocket, or in-process delivery   | Host transport                 | Serializes and carries AG-UI events without becoming their execution authority                           |
| Display semantics                              | Agent Stream Protocol          | Normalizes raw events or a compact checkpoint plus suffix into stable blocks and active accumulations    |

The [Harness event contract](../a13n-harness/12-events-observability-and-usage.md) owns the source stream. [Harness UI local storage and recovery](../a13n-harness-ui/03-local-storage-and-recovery.md) own local retention. [Service facts and delivery](../a13n-service/07-facts-and-delivery.md) owns hosted run facts, display and the session stream.

## Dependency Direction

```mermaid
flowchart LR
    Host[Harness UI or another Host] --> Protocol[a13n-stream-protocol]
    Protocol --> Harness[a13n-harness]
    Protocol --> Pydantic[Pydantic AI]
    Protocol --> Agui[AG-UI schema]
    Protocol --> Acp[ACP schema]
    Harness --> Pydantic
    Host --> Store[Host persistence and fan-out]
    Host --> Surface[CLI or embedding adapter]
```

Harness supplies the source stream and has no dependency on Agent Stream Protocol. Agent Stream Protocol uses public Harness events and shared internal helpers from the co-versioned Harness, Pydantic AI event types, and the upstream AG-UI and ACP schema libraries. Hosts consume the projection and own Session persistence, replay, and transport.

Harness and Agent Stream Protocol are one release group. A `release/a13n-harness-v<version>` release assigns both distributions the same version, and the published Protocol artifact requires that exact Harness version. This shared release defines the supported source event union; runtime protocol-profile negotiation is not part of the process-local observer.

## Observer Contract

The single-Run observer contract is intentionally small; `HarnessAguiStreamObserver` exposes the same API for a root stream with inline children:

```python
type AguiEventProcessor = Callable[
    [HarnessStreamEvent[Any], Event],
    Event | None,
]


class HarnessAguiObserver:
    def __init__(
        self,
        *,
        processor: AguiEventProcessor | None = None,
        retain_events: bool = True,
    ) -> None: ...

    @property
    def thread_id(self) -> str | None: ...

    @property
    def run_id(self) -> str | None: ...

    async def resume(
        self,
        history: AsyncIterable[HarnessStreamEvent[Any]],
    ) -> None: ...

    def observe(
        self,
        item: HarnessStreamEvent[Any],
    ) -> tuple[Event, ...]: ...

    @property
    def event_count(self) -> int: ...

    def snapshot(self, *, start: int = 0, stop: int | None = None) -> tuple[Event, ...]: ...
```

`event_count` counts accumulated post-processor frames. `snapshot` returns detached frames in the half-open range `[start, stop)`; omission of `stop` uses the current count, and the no-argument call returns all frames. Invalid ranges fail explicitly. A Host can capture the count once and read that fixed prefix in bounded batches while later events accumulate. These positions are local to one observer, not Harness source sequence numbers or Host transport cursors. The Host still owns publication visibility and replay-to-live cutover.

With `retain_events=False`, conversion and processing remain identical but no event journal is retained. `event_count` is zero and `snapshot()` rejects the request rather than returning an apparently complete empty history. Atomic `resume()` rebuilds conversion continuity without retaining historical frames in this mode. Hosts using compact display choose this mode. Child multipart converters are released at the parent's accepted delegation completion, not at a child provider's last token.

The first successfully observed item binds `HarnessAguiObserver` to the source `thread_id` and `run_id`. Later items must carry the same correlation.

`HarnessAguiStreamObserver` provides the same observation, processor, snapshot, and atomic resumption API for a root Harness stream containing forwarded inline child observations. The first item binds the root identity. Each source Run has independent multipart conversion state and stable Thread correlation, while one accumulator preserves the Host's ordered stream. Child text, reasoning, tool results, and custom facts carry `subagentRunId`; attribution does not rewrite their converted message or native tool-call IDs. Hosts namespace display identity by that attribution rather than treating it as a new execution or continuation ID. Child logical Run-start observations do not emit nested `RUN_STARTED` events in the parent stream. Host-managed asynchronous executions use independent stream observers and retain their own checkpoint and Environment publication boundaries.

`resume()` is valid only on a fresh, unbound observer. Its `history` is a finite asynchronous iterable containing the exact ordered public source-item prefix selected by the Host: one Run for `HarnessAguiObserver`, or one root stream and its inline children for `HarnessAguiStreamObserver`. The Host owns history retention and decoding, cursor and gap semantics, duplicate exclusion, the finite replay boundary, and the subsequent replay-to-live cutover; the observer imports no storage or transport type and does not acknowledge the history source.

Each historical item follows the same conversion, processor, validation, and accumulation path as `observe()`, but `resume()` returns no historical events for republication. After successful exhaustion, `snapshot()` contains the reconstructed post-processor sequence and later `observe()` calls continue from the reconstructed multipart state. A non-empty history binds the fresh observer to its source `thread_id` and `run_id`; resumption never rewrites source correlation, combines unrelated root Runs, reconstructs a Harness execution, or treats AG-UI events and display snapshots as source history.

The complete resumption is atomic with respect to observer state. The observer stages reconstruction separately and adopts it only after the history iterable exhausts successfully. An iteration failure, invalid source item, changed correlation, conversion failure, processor failure, or cancellation leaves the original observer fresh. Calling `resume()` after any successful observation or resumption is an error.

One observer is a serial-call object. While `resume()` is in progress, `observe()` and another `resume()` fail with `AguiObservationError`; properties and `snapshot()` continue to expose the pre-resumption fresh state. Failure or cancellation clears the in-progress gate so the Host can retry with another complete history iterable.

`DisplayFold` accepts the same optional processor at construction and restoration. It applies Host content replacement or omission before its payload bounds, event sequencing and common display fold, so live frames and persisted items represent the same processed content. On restoration, the Host passes the original stable processor configuration and `retain_content` policy as runtime options.

A processor is replay-stable: its result derives only from the supplied source item, converted event, and stable Host configuration. It retains no mutable processing state and performs no persistence, publication, acknowledgement, or other externally observable side effect. Replaying the same ordered history with the same configuration therefore reconstructs the same retained event sequence.

`observe()` performs one complete operation:

1. stage the multipart conversion state for the source item;
2. convert the source item to one or more AG-UI events;
3. call the optional processor once for each converted event;
4. omit only events for which the processor returns `None`, then frame retained oversized custom events;
5. commit the staged conversion state and accumulate retained events;
6. return detached copies of the events added by that call.

Without a processor, every converted event is retained unchanged. A replacement must preserve the AG-UI event type and source-derived Thread, Run, message, tool, and lifecycle correlation. A processor cannot turn another observation into a lifecycle event or expand one event into several.

All events produced from one source item are converted and processed before the observer changes its state or accumulator. A conversion failure, invalid processor replacement, or processor exception leaves the current source item unaccumulated. `snapshot()` returns detached copies of the complete post-processor event sequence. The observer does not compact chunks, remove lifecycle boundaries, create cursors, or apply a retention limit.

A Host persists incrementally from the values returned by live `observe()` calls rather than injecting a storage callback into the observer. Historical events reconstructed by `resume()` are accumulated for state and snapshot continuity but are not returned for duplicate publication. This keeps event conversion and reconstruction independent from asynchronous databases, brokers, and transports.

## Compact display semantics

The shared display fold consumes converted, post-processor events and maintains ordered text, reasoning, tool-call and observation items. Stable identity includes inline scope; argument completion does not imply tool success. Host-assigned coverage records the position that created and last changed each item. Hosts choose value retention independently of item identity and observation selection. Items support inline values, truncation metadata and Host-owned content references; storage and authorized retrieval belong to the Host. Service owns its [display persistence](../a13n-service/07-facts-and-delivery.md#checkpoints-and-display).

Each observed frame delivers raw AG-UI, a Host stream position, and a nullable `item` patch. `ItemPatch.changes` applies in order by stable item ID. One event can create an observation and change several existing items. An incomplete fragment emits no patch; reassembly emits the change at the completing frame. Hosts coalesce unpublished adjacent fragments before allocating display sequences and flush them before freezing a checkpoint. Published events are immutable.

| Operation | Meaning                                                                                                                                                                                  |
| --------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `create`  | Insert the complete initial `item`, including its ordinal.                                                                                                                               |
| `update`  | Modify an existing `id`. `fields` replaces item-level fields. `unset` removes content keys, `set` replaces content values, and `append` adds `text` at a content-relative object `path`. |

Apply an update in `fields`, `set`, `unset`, `append` order. An append extends a local inline string; a field represented by a retained reference keeps its preview until a later replacement or snapshot. Replacing or removing a field clears its reference. A consumer without the item baseline recovers it from the Host before applying further patches. A model call named by a Run’s deferred outcome is `waiting`; other unfinished items at the terminal boundary are `interrupted`. A completed or failed item retains its own outcome.

The fold supports detached changed-item capture with parser continuation for Host checkpoints. Its change tracking is independent of live delivery draining: consuming live updates cannot hide checkpoint changes, and capturing a checkpoint cannot consume live updates. A previously captured value remains unchanged when the producer later revises an item. Complete export remains available.

A compact baseline and an intact sequence of item patches reconstruct the fold’s display under the Host’s live value policy. Replacing the baseline reconciles committed output, attempt replacement, or a delivery gap. Display is presentation state; execution history and terminal authority remain with the Host. The memory target is retained display content plus active conversion state and bounded delivery buffers.

### Live tool progress

`a13n.harness.tool_progress` carries a Harness extension payload with `tool_call_id: str`, nullable `progress` and `total` numbers, and a nullable plain-text `message` of at most 512 characters. Locally executed MCP tool calls correlate notifications using the original call identity and inline scope. The producer coalesces rapid updates per call in roughly 250 ms windows, keeping the latest value while the call is active. This channel carries request progress notifications; MCP Task status polling is separate.

The display fold attaches the latest update to the matching `in_progress` tool call. It clears the overlay when the call or its execution ends. Observer history, exported items, checkpoint deltas, parser continuation and model messages exclude progress. A live transport may deliver progress on a lossy lane separate from its contiguous display suffix; a checkpoint does not restore the overlay.

### Live desktop overlay

`a13n.desktop.overlay` forwards the Harness overlay snapshot as a live `CUSTOM` event. Its source event payload carries `revision`, `target`, `items`, `virtual_cursor`, and `ttl_ms`; clients replace the entire overlay and apply the TTL locally. Each snapshot is independent, so a newer one supersedes any dropped update. The display fold returns `item=None`. Observer history, display Items, and checkpoint continuation exclude overlays; the Host's transient delivery lane can carry them outside the contiguous durable suffix.

### Reply memory sources

At `TEXT_MESSAGE_END`, assistant text items receive `content.memory_sources` from automatic memory delivery observations seen in their own inline scope during this Run. The corresponding patch sets `memory_sources` once, rather than repeating it on each text delta. Sources are historical delivery evidence, not model citations, a promise that all supplied content remains in the current model context, or an inventory of inherited history and explicit memory tool reads.

Each source contains `kind` (`file` or `record`), mount name `memory`, nullable Host-enriched `memory_id`, delivery `status`, `records: [{id, sha256}]`, `files: [{path, sha256, bytes, truncated}]`, nullable change-feed `cursor`, and `sources_truncated`. Record status is `recalled`, `failed` or `timeout`; file status is `full`, `changes`, `unchanged`, `omitted` or `unavailable`. Empty arrays do not turn unavailable or omitted delivery into successful loading. Digests identify the delivered text or file prefix; they are neither retrievable content nor proof of model use. The Harness memory contracts own delivery selection and source bounds.

The fold retains current delivery evidence per inline scope in continuation, replacing observations of the same memory kind without rewriting completed messages. A Host may carry this evidence across replacement attempts of the same Run while resetting parser identities. Old observations without record/file references do not fabricate empty evidence; old snapshots remain readable, and an absent reply field means source evidence was not captured. Consumers merge live item metadata into message content and retrieve committed items after a delivery gap; they do not reconstruct historical sources by searching current memory.

### Reply citations

`a13n.text_citations` supplements an assistant text message in its root or inline-child scope. The standard custom envelope carries `value.event = {message_id, citations}`. An optional `replace: true` marks an authoritative annotation snapshot, including an empty array that clears previous citations. Each citation has one to four sources: `web` sources carry `url`, `document` sources may carry an opaque `document_id`, and either can include a title and excerpts. Each item keeps a prefix of up to 64 distinct citations in encounter order, with a compact UTF-8 JSON budget of 24 KiB. Titles keep up to 256 characters and up to two excerpts keep 512 characters each. Locators over 2,048 characters are omitted rather than shortened into a different URL or document ID.

An optional anchor has `kind` (`content` or `marker`), `start`, and `end`. Offsets are zero-based, half-open Unicode code-point indices into the item's full `text`, with `0 <= start < end`. A content range identifies the cited claim; a marker range identifies a written citation token. An absent or out-of-range anchor keeps the source without an inline placement. Consumers treat provider URLs as untrusted and never infer source URLs for unresolved markers.

Citations can arrive with the text part's end or in a later annotation delta before the model request ends. The fold adds citation metadata and advances stream coverage without changing the text item's state, ordinal, or timestamps. Live item patches set the current `citations` array on updates; saved items keep it in `content.citations`. Displays retain cited and uncited assistant text from open model requests in the revisable tail until the request settles, preserving late annotations across checkpoint cuts. The next request can be announced while the previous native stream is still draining.

## Standard Event Conversion

The observer uses standard AG-UI events for direct semantic matches:

| Public source observation                        | AG-UI representation                                                                   |
| ------------------------------------------------ | -------------------------------------------------------------------------------------- |
| Assistant `TextPart` start, delta, and end       | `TEXT_MESSAGE_START`, `TEXT_MESSAGE_CONTENT`, and `TEXT_MESSAGE_END`                   |
| `ThinkingPart` start, delta, signature, and end  | Reasoning message events and `REASONING_ENCRYPTED_VALUE`                               |
| Completed `ToolCallPart` at its end observation  | `TOOL_CALL_START`, complete `TOOL_CALL_ARGS`, and `TOOL_CALL_END`                      |
| Successful function or output tool return        | `TOOL_CALL_RESULT`                                                                     |
| Logical `run_started` observation                | `RUN_STARTED` with `protocolVersion: "1.0"`                                            |
| Completed terminal `HarnessRunResultEvent`       | `RUN_FINISHED` with success outcome and a JSON-safe result when available              |
| Cancelled terminal `HarnessRunResultEvent`       | `RUN_FINISHED` with cancelled outcome                                                  |
| Suspended terminal `HarnessRunResultEvent`       | `RUN_FINISHED` with interrupt outcome and one interrupt per deferred target call ID    |
| Failed terminal `HarnessRunResultEvent`          | `RUN_ERROR` with the Harness-owned public failure                                      |
| Inline delegation lifecycle in a stream observer | `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, or `SUBAGENT_ERROR`                           |
| Non-success tool return or retry prompt          | Namespaced `CUSTOM` preserving authoritative Harness correlation and public payload    |
| Other native Pydantic AI `CapabilityEvent`       | Namespaced `CUSTOM` preserving Capability, Tool-call, Harness correlation, and payload |

### Tool results, inputs, and multipart state

- **File evidence:** `a13n.filesystem.edit_applied` contributes `applied_edit` with `alias`, `file_path`, `before` and `after`. The Host supplement `a13n.harness-ui.host_locations` carries `value.event = {tool_call_id, host_locations}`. The fold preserves these locations on the matching tool item independently of its arguments, result and edit. The Host owns location verification and guest filtering.
- **Tool results:** Successful tool results use the Harness-annotated execution value (or full `ToolReturnPart.content`) as `TOOL_CALL_RESULT` with `role: tool` and original tool-call ID. JSON values stay text; explicit native content maps to ordered AG-UI `TextPart`, `ImagePart`, `AudioPart`, `VideoPart`, or `DocumentPart` (`UrlSource` for HTTP(S) URLs, `FileSource` for provider handles, payload-omitted descriptors for binary/unsafe URLs—never inline bytes or base64). Order, duplicates, and `display: false` annotations are preserved; supplemental media stays model-only. Host supplement `a13n.tool_images` (and legacy `a13n.harness-ui.tool_images`) carries `value.event = {tool_call_id, images, unavailable}` and optional `subagentRunId`, attached to the matching tool item as `tool_images` and `tool_image_unavailable` (Hosts own image authorization and fetching). `DeferredToolResultsEvent` projects only `event_kind`, `call_ids`, and `approval_ids`. First-party JSON failures marked `a13n.system-failure=true` in `TOOL_CALL_RESULT` metadata mark the display item failed while preserving native content.
- **Structured serializers:** Pydantic models and dataclasses keep their runtime serializers (including when nested). If a model/dataclass contains native content or binary fields, it emits a single `payload_omitted` descriptor before invoking any custom serializer.
- **Input events:** `InputTextEvent` maps to `a13n.input.{user,steering,context,recovery,async_subagent,background_process}` with `event.{input_id,source,content: str}`; `InputMediaEvent` maps to `a13n.input.media` with payload-free descriptors (HTTP(S) URL + media type, provider `file_id`/`provider_name`, or `payload_omitted: true` + byte size for binary/data/local URLs). Each carries `role` (`user` for authored input/steering, else `system`), `message_id` (derived from Run + sequence; multipart groups share `input_id`), and standard top-level `metadata`. `AUTHORED_INPUT_EVENT_NAMES` exports `{"a13n.input.user", "a13n.input.steering"}`. Cache markers produce no presentation event.
- **Content metadata:** `ContentMetadata` (owned by Harness, re-exported here) carries caller JSON metadata plus `display` (default `true`), optional `source_id`, `media` (default `false`, `true` for media events), and optional `preview` from Harness [content annotations](../a13n-harness/16-input-model-and-output.md#content-annotations) or `TextContent.metadata` (`vendor_metadata` is excluded). The preview is a Host-bounded display excerpt carried in metadata without changing the observed content or granting access to the original. Consumers hide `display: false` content; processors preserve role, identity, and metadata.
- **Multipart state and native calls:** `RunStartedEvent.input` is populated only from a Host's actual `RunAgentInput`. The observer tracks the current model-request index, open part identities, accumulated tool name, emitted text/reasoning flags and the active request's text identities and pending citations. Reasoning messages use part indices because one provider `ThinkingPart.id` can yield multiple summary parts; open parts keep their identity if the next request is announced during steering. A native `ModelResponseRejectedEvent` closes the rejected response's open presentation parts before its `a13n.pydantic_ai.model_response_rejected` observation. Subsequent text and reasoning messages and generated tool-call IDs use a new attempt namespace within the same request. The first attempt of each request keeps the ordinary identities. Tool-call start/delta events remain `CUSTOM` and emit a single standard `TOOL_CALL_START`/`ARGS`/`END` sequence at `PartEndEvent`. Provider-executed `NativeToolCallPart` events stay `CUSTOM` while tracking part identity across deltas and continuations. Missing starts on valid text/reasoning deltas are synthesized from the event; metadata-only text deltas (such as post-end citations) emit `CUSTOM`; conflicting part kinds/identities raise a conversion error.
- **Reasoning text:** The first non-empty source fixes the text source for the part; summary `content` wins when summary and plaintext `provider_details["raw_content"]` first arrive together. For raw reasoning, the observer applies callback deltas in arrival order once it has seen a `raw_content` list or opened the part for a recognized Responses provider (`openai`, `azure`, `bedrock-mantle`, or `bedrock_mantle`). Cumulative snapshots contribute unseen text in entry order, including at `PartEndEvent` when earlier callbacks were ineligible. The observer inserts a blank line between chunks from different entries. Signatures stay in `REASONING_ENCRYPTED_VALUE`, and unmapped metadata-only events remain `CUSTOM`. The observer continuation stores raw entry lengths and the last emitted entry index without retaining reasoning text.

## Complete Custom Fallback

An observation without a direct standard representation is never silently dropped. It becomes:

- `a13n.harness.tool.<name>` for a typed Tool extra extension;
- `a13n.harness.<kind>` for another `HarnessExtensionEvent`;
- the unchanged native `CapabilityEvent.kind` for a Capability event; or
- `a13n.pydantic_ai.<event_kind>` for another Pydantic AI event.

The Tool specialization makes semantic events such as `a13n.harness.tool.filesystem.changed` directly subscribable without changing the source representation. Its `CUSTOM.value.event` remains the complete `HarnessExtensionEvent`, including Tool call correlation and the namespaced Tool event name.

The `CUSTOM.value` is:

```python
{
    "thread_id": item.thread_id,
    "run_id": item.run_id,
    "sequence": item.sequence,
    "occurred_at": item.occurred_at.isoformat(),
    "event": public_source_representation,
}
```

A Harness extension uses `model_dump(mode="json", by_alias=True)`. A Pydantic AI-compatible event uses the concrete runtime value's Pydantic JSON-mode serializer with aliases enabled; the observer does not snapshot the installed `AgentStreamEvent` union or maintain an event-kind registry. A native `CapabilityEvent` uses its concrete `kind` as the custom name and retains `kind`, `capability_id`, optional Tool-call correlation, and its public payload inside `CUSTOM.value.event`. Unknown native Capability events use the native event-family serializer to recover the original flattened payload. User-defined kinds require no first-party converter or allowlist. Serialization warnings are conversion failures rather than permission to emit a partial representation. A value may satisfy the Harness process-local `AgentStreamEventProtocol` while lacking a Pydantic-compatible JSON serializer; such a value fails conversion atomically, and the observer does not invent a serializer for it. The shared Harness/Protocol release defines these source fields; the fallback does not introduce a manual event allowlist, custom schema registry, or independent version negotiation.

A source item with a direct standard mapping can have a custom supplement when the standard event does not express its domain metadata: inline delegation retains invocation and ownership details, and reply citations enrich assistant messages. The processor receives both the source item and each converted event, and a Host can separately retain source records when its product requires them.

### Large Custom Events

All oversized custom events use a generic lossless framing codec after whole-event processing and validation. A custom event whose JSON encoding is at most 48 KiB remains intact. Larger events become ordered `CUSTOM` frames named `a13n.stream.fragment`, each carrying `{id, index, count, data}`. The ID derives from the source Thread, Run, sequence, and retained converted-event index; zero-based indices and count describe the fragments of the original custom event JSON. Data chunks contain at most 4096 code points, keeping each encoded frame below the App's 64 KiB payload bound. Framing does not rename domain fields, render content, or imply another event lifecycle.

`fragment_custom_event` exposes the same codec to other producers. Clients reassemble frames before interpreting the original custom name and value. `CustomEventAssembler` supports interleaved identities and retains at most eight pending events with a combined 64 MiB text budget by default. Invalid order, inconsistent counts, missing fragments, invalid JSON, or exceeded budgets never produce a partial domain event; the assembler reports an observation gap. Consumers own subscription lifetime and discard incomplete assemblies on reset. Transport loss remains possible and does not invalidate completed tool effects. Processors see the original complete custom name and value before fragmentation, so visibility filtering is independent of event size. Fragments are not independently meaningful domain observations.

## Lifecycle Ownership

Agent Stream Protocol translates explicit lifecycle facts; it does not create them from local control flow. Constructing or resuming an observer, opening a subscriber, catching an exception, losing a transport, or committing Host state does not by itself emit a run lifecycle event.

Model-request lifecycle extensions use the generic custom fallback because they are not equivalent to AG-UI Run lifecycle. Harness publishes one logical Run-start fact after preparation and at the beginning of public iteration, including Runs with no model request. The observer translates that fact, not the first token, model request, Host admission, or connection.

Suspended results carry one interrupt for each deferred call or approval. `id` uses the deferred target call ID for answers; `toolCallId` uses the associated model call ID for transcript correlation. These IDs are equal for direct calls. Reasons are `external` or `approval`; metadata retains the actual target tool name, arguments, and deferred metadata. These observations do not replace Host pending-request validation, continuation selection, or partial-answer policy. Terminal usage includes cache-read and cache-write input counters; it remains presentation, never a replacement for usage reports or the accounting ledger. Provider/model attribution is absent when the aggregate does not establish it.

On a real terminal result, open text and reasoning presentations end before the terminal event; incomplete tool calls are not fabricated as completed. Inline child completion derives from the delegation lifecycle after output projection and state retention, not the private child result consumed by Harness. The stream observer closes that child's open presentations before its standard terminal child event. Failed or cancelled inline invocations use `SUBAGENT_ERROR` only when the corresponding failure observation exists. Preparation failures without a child Run ID retain custom facts without inventing an identity.

A Harness stream that ends through an unhandled exception or cleanup failure without a terminal item does not gain a synthetic terminal event. Host acceptance, persistence commit, cancellation request, reconnect, and external delivery remain separate Host facts.

## Host Processing and Persistence

The optional processor is the policy seam. It can drop observations or replace only declared standard-event content fields while preserving type, timestamp, role, lifecycle variant, custom name, identities, and source correlation. A `CUSTOM.value` is the public source representation and is therefore retained unchanged or dropped as a whole. Host-specific metadata belongs in the Host-owned retained or delivery envelope rather than a rewritten protocol structure. Agent Stream Protocol has no built-in allowlist that suppresses otherwise public Harness events and adds no second visibility policy over the public source stream.

Host persistence wraps AG-UI events in any IDs, sequence numbers, timestamps, transaction records, or replay cursors required by that Host. Those values are not part of the observer because their identity and durability depend on the owning Session, Execution, and store. When a Host supports observer reconstruction, it additionally retains or reconstructs the exact typed Harness source prefix accepted by the selected Harness/Protocol release and supplies that prefix through `resume()`. AG-UI delivery records and visible blocks alone are not substitutes for native source history because conversion has multipart cursors. Alternatively, a Host saves and restores the observer's explicit conversion continuation with stable processor configuration; this contains identities, open part cursors and inline-child routing, not raw token history.

The observer's in-memory accumulation and history reconstruction are conveniences for process-local continuation, inspection, and snapshot access, not a durable event log or replay authority. A Host that starts a new Harness Run after worker takeover creates a new observer for that new `run_id`; it may retain earlier Run projections in the same Host timeline without feeding them into the new observer.

A Host derives a compact display with one stream observer per independently executed root or asynchronous child Run, preserving inline-child attribution within that stream. Its replay-stable processor may drop encrypted reasoning and unrelated custom events, redact or truncate declared Tool content fields, and clear `RUN_FINISHED.result` when closed text already represents the final answer. The Host owns retention limits, durable selection, paging and checkpoint acknowledgement; the shared normalizer owns block content and parsing continuation.

### Pending interactions

Hosts project pending MCP elicitation as `McpElicitation`: the request identity, originating Thread, Run and tool call, MCP server attribution, expiry, message, and either a bounded Form schema or an HTTP(S) URL with a display host. `PendingInteractions` replaces the pending set for a Thread; an empty set clears it. The Host owns response authorization and external dispatch.

## Normalized Display Checkpoints

A normalized snapshot contains completed blocks, active blocks with accumulated text or arguments, and the continuation required to interpret the next event. Stable block IDs, ordinals, source positions, timestamps and lifecycle state survive export and restore. Completed blocks replace their accumulated fragments; token boundaries are not retained. Response rejection interrupts in-progress calls opened in that request attempt and scope. Interrupted calls remain revisable until the request ends: a new `TOOL_CALL_START` starts fresh content even when it reuses the provider's tool call ID. Export is detached and pure: it does not synthesize END, interrupt a block, finish a tool, or imply execution completion.

Continuation includes the next ordinal and semantic position, response grouping, per-scope open-request text and tool identities and memory delivery evidence, unfinished argument observations, incomplete custom assemblies and, for producer conversion, native observer cursors. An AG-UI consumer needs the normalization continuation but does not execute the native converter. Incomplete JSON or custom fragments are not valid completed domain content.

Tool items derive their disposition from the converted result. `skipped` settles the item as completed with its original outcome; `failed`, `denied`, `interrupted`, `retried`, and legacy retry prompts mark the display item failed. Failure messages use bounded public result content. A matching typed source may fill in a missing disposition on a complete result without adding source-only details. Partial or rejected assemblies do not settle the item.

For every supported ordered event cut, normalizing the full stream equals restoring the exported prefix and normalizing the intact suffix. Equality covers content, identities, ordering and lifecycle, not original token boundaries. Interleaved inline scopes and fragmented custom events obey the same invariant. Host page retirement must preserve the next ordinal and may retire only immutable blocks; a historical window alone is not a resumable baseline.

Restoring display state does not resume provider generation or execution. The Host owns attempt replacement and terminal/interruption policy separately. The parser continuation belongs to the producer. Display consumers use compact items and patches.

## Failure and Schema Boundary

An invalid source type, source event without a Pydantic-compatible JSON representation, changed Run correlation, conflicting multipart identity, failed AG-UI construction, invalid processor replacement, or processor exception is reported to the caller. A failed `resume()` additionally leaves the observer fresh so the Host can retry with another complete history iterable. Completed output is normalized to JSON before accumulation; when a valid code-first output has no JSON representation, `RUN_FINISHED.result` is omitted and `rawEvent.result_omitted` records that presentation fact while the source Harness result remains available to the Host. The observer does not convert its own failure into a synthetic Harness or AG-UI lifecycle fact.

Standard AG-UI names and fields retain their upstream meaning. The selected Harness/Protocol release and its pinned AG-UI dependency define one current observation schema. Hosts and renderers consume that schema together; source history supplied to `resume()` uses the same current public source types. Superseded pre-public event formats have no migration, name aliases, or dual-read path. Native user-defined and unknown Capability events remain observable through their original `kind` and payload; this is current extensibility, not support for an older observation schema.

## Invariants

1. Agent Stream Protocol observes public Harness stream items; observer resumption reconstructs observation state and never executes or resumes an Agent.
2. A single-Run observer binds to exactly one Harness Thread and Run. A stream observer binds to one root and maintains independent correlated state for its inline children, including during resumption.
3. A fresh observer atomically adopts a successfully exhausted finite source history or remains fresh after resumption failure.
4. Lifecycle facts originate in the Harness source stream; the observer does not infer them from Host or transport behavior.
5. A successfully converted direct semantic match uses standard AG-UI meaning, and every other successfully converted public observation falls back to `CUSTOM`.
6. No converted event is dropped by default; only the replay-stable Host processor can explicitly omit one.
7. One source item is processed and accumulated atomically, and returned events and snapshots are detached from observer state.
8. The observer owns no durable identity, history retention or selection, cursor, gap policy, durable replay, fan-out, backpressure, cancellation, or transport behavior.
9. AG-UI observation and reconstruction never become Harness continuation state or strengthen a Host lifecycle fact.

## External ACP turns

`a13n_stream_protocol.acp.AcpRunStream` projects live [ACP session updates](../a13n-harness/25-acp.md) into AG-UI payloads consumable by `DisplayFold.fold()`. The Host publishes authored input and settles the Run. Assistant text and thought chunks use AG-UI text and reasoning events. A start or progress update for an unseen Tool call closes the active segment; an update for an already-tracked call leaves it open, including after the call completes. A nonempty text thought starts a reasoning segment when text is active, and compaction updates and summary chunks close the active segment. ACP tool updates own each tool card and its result; `a13n.acp.tool` enriches the existing card with status, locations, and diff or terminal content. Plan and context-window usage are `a13n.acp.plan` and `a13n.acp.usage` observations. ACP user-message echoes do not publish hidden prompt context.
