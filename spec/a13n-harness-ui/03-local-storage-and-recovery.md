# Local Storage and Recovery

## Design Position

Harness UI keeps execution persistence continuation-oriented:

1. editable YAML, MCP JSON, and local Markdown files own desired resources and global defaults;
2. data-root Content Plugin ID directories contain editable local files with optional Git provenance;
3. SQLite owns accepted-generation indexes, Project/resource lookup projections, terminal Project Model preferences, sticky Thread configurations, current shared browser drafts, execution heads, selected references, and browser push subscriptions/VAPID identity;
4. immutable content-addressed files own normalized configuration generations, resolved Run compositions, and complete continuation checkpoints;
5. live runtime objects, presence, and native terminal sessions remain in process memory.

The store supports local restart, inspection and native Shell supervision recovery. It persists retained tool records, frozen execution composition, native start correlation, cancellation intent and completion delivery state. Ordinary root input queues, active model invocations and arbitrary Python call stacks remain process-local. [Bot and Connector Ingress](12-bot-and-connector-ingress.md) owns the bounded durable Bot input queue, intentional messages, scheduling state, private Connector configuration and selected-input inbox; those records do not restore root receipts or authorize uncertain replay. Harness UI uses local OS ownership locks rather than distributed worker leases.

## Persisted Values

| Value                                                                                | Storage                               | Authority                                                                                          |
| ------------------------------------------------------------------------------------ | ------------------------------------- | -------------------------------------------------------------------------------------------------- |
| Desired resource definitions and global defaults                                     | YAML and local Markdown files         | Human-editable desired behavior                                                                    |
| Installed Content Plugin directories                                                 | Data-root files                       | Current optional plugin availability and editable files                                            |
| Thread scratch and submitted attachments                                             | Data-root Thread directories          | Disposable working files and retained input files                                                  |
| Accepted configuration generation and resource indexes                               | SQLite plus immutable object          | Current complete validated file and plugin generation                                              |
| Thread metadata head, sticky configuration head, and initial-state reference         | SQLite                                | Identity, mutable presentation, defaults, and first-Run bootstrap                                  |
| Thread external business context head                                                | SQLite                                | Latest private runtime metadata and headers, independent of history and execution authority        |
| Empty initial `HarnessState`                                                         | Immutable object                      | Harness-generated Thread identity before any selected Run                                          |
| Resolved Run composition                                                             | Immutable object                      | Exact behavior and dependency provenance captured for one Run                                      |
| Root or child continuation bundle                                                    | Immutable object                      | Exact selected `HarnessState` resume authority                                                     |
| Child execution heads                                                                | SQLite                                | Segment correlation, saved status, and selected checkpoint                                         |
| Compact child display                                                                | Immutable child checkpoint            | Inspection history only                                                                            |
| Environment-state references                                                         | SQLite plus immutable files           | Current Host-authoritative state                                                                   |
| Browser push subscriptions and VAPID identity                                        | SQLite                                | Device opt-in delivery destinations; never execution or delivery history                           |
| Shared browser drafts                                                                | SQLite                                | Current synchronized composer content and Run choices, not execution or continuation authority     |
| Participant presence and native Host terminal sessions                               | Process memory                        | Current shared instance only                                                                       |
| Retained tool records, cancellation and completion delivery                          | SQLite plus immutable payloads        | Execution identity, retained results and pending notification                                      |
| Envd Session descriptors and native Shell start/process identity                     | SQLite plus immutable execution state | Exact native attachment under local ownership                                                      |
| MCP OAuth client registration, grant, absolute expiry and account fences             | Private SQLite                        | Application-owned authorization under [MCP OAuth](02-agent-composition-and-snapshots.md#mcp-oauth) |
| Root receipts, active tasks, Models, live credentials, clients, adapters and streams | Process memory                        | Current App only                                                                                   |
| Logs and OpenTelemetry                                                               | Configured process outputs            | Diagnostics only                                                                                   |

[File Memory](08-file-memory.md) has separate mutable plain files under the selected configuration root. Root and child checkpoint bundles carry optional memory cursor positions, not memory file snapshots. Its maintenance manifest and per-scope lock do not change SQLite head coordination or authorize Thread continuation. Each scope's observation-only Memory Thread uses ordinary continuation, transcript and usage storage with a nullable unique `memory_scope`; null preserves existing ordinary Threads. Each automatic round preserves display history while starting fresh model context. The scope lock serializes organizer admission, not arbitrary foreground file writes.

Host-local API keys and native Copilot OAuth grants have independent private files outside SQLite and immutable objects. Copilot's file also owns its nonsecret account/source binding; shared CLI tokens remain in the selected external source. [Model Authentication](02a-model-authentication-and-account-stores.md) owns their schemas, publication, logout, and durable grant-coordination semantics. Live credential objects remain process-local; neither native nor shared secrets enter continuation storage. MCP OAuth grants use the private SQLite account store, including an independent credential version, generation retirement and a durable uncertain-refresh marker; pending browser login attempts remain process-local.

[Live Mode](10-live-mode.md#persistence-and-api) adds a unique configuration-root Live Thread scope and independent immutable voice-transcript head. Speech history remains separate from Harness continuation and never authorizes task or report replay.

## External Business Context

Each Thread has one private SQLite `ExternalContext` head containing JSON `metadata` and string `headers`. Legacy rows without a head read as empty. The trusted App integration API replaces the complete value; an empty value clears it. Omitting an update preserves the latest value across Runs and App restarts. A successful context update commits independently of prompt admission and can occur while a Run is active.

This head is independent of presentation metadata versions, sticky configuration, selected history and execution authority. Clearing or selecting a Harness checkpoint does not clear or restore external context. Ordinary Thread projections, model prompts and inspection results do not expose it automatically. Credentials, identity and authorization retain their existing owners.

The runtime binds a detached snapshot to each new root or child Run as described in [External Runtime Context](05-runtime-subagents-and-surfaces.md#external-runtime-context). Completion and checkpoint publication never write this head. A newly delegated child starts with its parent Run's snapshot and then owns its own Thread-local context; later parent updates do not mutate an already-created child. Removing the Thread removes its context with the row.

## Latest Root Execution

[Schedules](16-schedules.md) persist versioned definitions, Occurrences, and immutable Run origins. Occurrence settlement uses its current receipt, and the automation owner reconciles interrupted dispatch during recovery.

Each root Thread retains one compact `last_execution` summary in SQLite, independently of its selected continuation and latest successful `completion`. It records the admitted execution identity, status, submission/start/end times, optional Harness Run ID, and a bounded safe error code/message. Preparation can fail before a Run or checkpoint exists. Failures and cancellations never replace the latest successful completion marker.

The root coordinator records admission before starting execution effects, records the Run when available, and saves the terminal outcome before releasing waiters or publishing terminal status. A newly admitted attempt replaces the summary. Later transitions compare the execution identity, so an older attempt cannot overwrite a newer admission from another App. Rejected input, query failures, tool-local errors, and observation disconnects do not replace this root result. Error text uses the same safe failure projection as the live operation, bounded to 4096 characters; raw tracebacks remain diagnostic output.

The summary is inspection data, not a durable receipt, input queue, execution claim, or retry authority. An App that lacks matching live authority projects a saved `preparing` or `running` value as `unknown`, without rewriting shared storage or inventing an end time. This covers abrupt restart and independent Apps: execution might have stopped or might still run elsewhere. Confirmed terminal outcomes survive browser reload and process restart. No startup sweep declares foreign work interrupted, and no summary replays tools or unsaved input. If terminal persistence fails, the live operation reports the storage failure and the last durable active record remains unknown on later inspection.

Saved display-history Run errors remain inspectable alongside their surrounding transcript entry, without becoming model messages or changing existing message/part coordinates. They are observations already retained in selected checkpoints, not a new error journal. Surfaces avoid repeating the current failure both in history and in the latest-execution notice; a later admission does not erase older saved errors.

## Device and Environment Selection Storage

Device definitions remain desired files in the accepted generation. Thread configuration stores binding selections and the normalized default; immutable Run compositions retain the exact captured Devices and working directories used for that admission. [Devices and Environment Bindings](04a-devices-and-environment-bindings.md) owns their semantics and binding-state identity.

Online Device connections and keepalive tasks remain process-local. Thread-owned Session binding heads persist the admitted configuration version, concrete Session descriptor and retirement state. Retained native Shell records persist exact Session/process identity separately from live handles. Local-only selections have an empty added-binding collection and their local default. Storage upgrades preserve captured history and existing user data.

## Child Inspection Results

The existing immutable child checkpoint retains bounded activity snapshots and the latest complete final answer. Activity budgets do not truncate that final answer; bounded HTTP windows paginate it for human inspection. A later failed or interrupted segment does not replace the previous complete result with an activity preview. This remains inspection state, not a separate event store or continuation authority. Older checkpoints whose answers were already truncated remain readable but cannot recover bytes that were never saved.

## Tool Presentation Evidence

Root Runs can retain observed filesystem edit evidence in the corresponding tool-return's application-only metadata, under `a13n.harness-ui.applied_edit`. It contains the observed `alias`, `file_path`, `before`, `after`, and an explicit `omitted` flag. The existing selected `HarnessState` continuation serializes this metadata; it is not added to model-facing tool content, stored in a new event log, or published as a separate execution authority. Other tool metadata remains unchanged.

Association uses the exact Run and tool-call identity. The root collector retains the complete observed before/after text for each edit, without per-edit or per-Run preview omission limits. Historical records that already omitted content retain their explicit omission marker; current files or requested replacements cannot reconstruct that evidence. A later failed result can still carry an earlier observed edit. An event without a corresponding retained tool-return remains live-only. Existing opaque non-mapping tool metadata is preserved rather than replaced. The root display history retains captured result parts across model-context replacement. It remains checkpointed inspection content, not a permanent audit log of every event or unsaved effect.

The Host attaches `a13n.harness-ui.host_locations` to successful native filesystem results only when the selected alias still identifies a captured Direct Local or Local Envd directory, and the resolved file stays inside that directory. Up to eight `{alias, path, line?}` entries cover a file or search hits. Private packages, external Devices, peer-reported paths and unrecognized tools supply no such evidence.

Saved transcript projection exposes `host_locations` separately from optional `applied_edit`. Guest projections omit Host locations. Older continuations remain readable without migration. The UI never reconstructs applied evidence from requested replacements or current Host files. Native provider tool calls and returns use the existing transcript call/result shapes with an optional provider identifier, separate from local function-call identity.

## Project Model Preferences

The App stores the last explicit terminal Model choice as one Model resource ID per Project ID in the data root's SQLite database. This is user interaction state, not a resource definition, Project YAML default, Thread configuration axis, or continuation authority. The preference can precede creation of a cwd-derived Project resource using the same deterministic identity. Resource definitions and credentials continue to resolve from the accepted configuration.

Each explicit selection atomically replaces one Project's preference; reset deletes only that Project's preference. Short SQLite write transactions serialize updates with last-write-wins semantics, including across independent Apps. Different Projects never replace each other's entries. Reads, Runs, and shutdown do not write preferences. Active terminals do not subscribe to preference changes. A removed Project or Model does not turn a preference into a resource definition, and lookup never resurrects missing resources. Downgrading past this additive table discards preferences only; it does not rewrite Threads, checkpoints, or YAML. [Interactive CLI](07-interactive-cli.md#agent-selection-and-reasoning) owns selection and fallback behavior.

## Coordinator Roles and Ownership

`coordinator` contains `thread_id` (primary key, foreign key to `thread.thread_id` with restricted deletion) and non-null `auto_followup` (default true). Multiple rows may belong to the same Project. Project association comes from the existing Thread configuration; there is no duplicated Project or role column. Promotion inserts this record in a short writer transaction after validating that the existing Thread is an ordinary, unarchived, project-bound root. The App serializes promotion with current-process admission and rejects active roots or pending decisions. SQLite writer arbitration also serializes independent repository writers; idempotence is not implemented only as a process-local check. Promotion does not rewrite configuration, history, metadata or immutable objects. Direct Coordinator creation inserts the role record in the same transaction as its independent project-bound Thread and configuration head, after initial-state publication. A failed transaction exposes neither an ordinary Thread nor a partial role. Submission failure after successful creation retains the Coordinator identity.

`coordinator_worker` stores one immutable ownership edge per managed root: `worker_thread_id` is its primary key and foreign key to `thread.thread_id` with cascading deletion; `coordinator_thread_id` references `coordinator.thread_id` with restricted deletion and has a lookup index. A Coordinator cannot also be a worker. This relation carries no execution, task, delivery or scheduling state.

Coordinator-origin and human-assigned worker creation validate the unarchived Coordinator and same-Project root constraint and inserts the Thread, configuration head and ownership edge atomically. Initial-state object publication precedes the transaction. First-prompt admission follows creation; rejected admission retains the root and mapping and returns the created identity. Configuration mutation enforces each managed endpoint's fixed Project within the configuration-head transaction. Archive and follow-up changes leave ownership intact.

The replacement migration copies every old `project_lead` binding to `coordinator`, preserving its Thread ID and mapping `enabled` to `auto_followup`. It copies each `project_lead_worker` edge to `coordinator_worker` and then removes the old tables. The complete migration chain upgrades an existing database directly; no intermediate application version or manual repair is required. Repeated upgrade is a no-op. Existing titles, IDs, configurations, histories and immutable captures are unchanged. Other roots are not adopted.

## Thread Default Model Storage

The nullable `thread_configuration.default_model_id` column belongs to the mutable configuration head and participates in its existing expected-version mutation. An additive migration leaves existing rows null; it does not infer defaults from Project preferences, or historical Runs. Reopening the App preserves non-null defaults. Run compositions and continuation objects retain their existing schemas and captured effective Models.

## Bot Publication Pagination

Intentional Bot messages remain in their existing SQLite table independently of native checkpoints. An additive `(created_at, message_id)` index supports bounded chronological keyset windows, including tied timestamps, without rewriting messages or introducing a second transcript authority. Index creation scans existing rows under the migration transaction; old and new App versions can continue using the unchanged table and payload schema. Visible-result checks query publications correlated with the current retained inputs rather than relying on the latest-message window. [Bot publication](12-bot-and-connector-ingress.md) owns the control snapshot, page API and presentation semantics.

## Inbox Items

Additive table `inbox_item` stores [Inbox items](05-runtime-subagents-and-surfaces.md#inbox-posting) independently of native checkpoints and Thread unread state. A row has an opaque `inbox_` ID, root `thread_id`, posting `tool_call_id`, kind, title, Markdown message, `created_at`, and nullable `read_at` and `done_at`. A unique `(thread_id, tool_call_id)` constraint makes replayed posts return the existing row. An index on `(done_at, created_at, item_id)` supports Open and Done keyset pages, including tied timestamps. Read keeps its first time; Done also sets read when not already read; Move back to Open clears only `done_at`. Thread deletion cascades to its items; archive keeps them. Rows contain no execution state and are never replayed into a Run. Old App versions ignore the table.

## Browser Push Subscriptions

The data root stores one lazily generated VAPID private key and browser subscription rows in additive `web_push_key` and `web_push_subscription` tables. The private key survives App restart; its public counterpart is returned by the authenticated configuration API. Treat data-root backups as sensitive: rows contain push endpoints and encryption auth secrets. They are not configuration resources, model-visible state, or access credentials for the WebUI API.

The nullable `web_push_subscription.only_browser_id` restricts delivery to notices from that browser when set. Existing rows default to workspace delivery. A newly admitted browser run captures its optional `origin_browser_id` in its immutable composition. Deferred and restart admissions carry the original value forward. Legacy compositions have unknown origin.

An endpoint hash identifies one device subscription. A short registration transaction replaces its keys/origin, notification scope (`all`, `bot` or `inbox`) and [resolved display language](webui/04-workbench-interaction.md#localization), and refreshes `updated_at`, without recording activity. The additive preference migration preserves existing endpoints, keys, activity, timestamps and VAPID identity, defaulting existing subscriptions to `all` and `en` until their browser next synchronizes. Scope is checked during recipient dispatch and again before network delivery so queued ordinary Chat alerts do not bypass a newly saved Bot-only or Inbox-only preference. A separate existing-row activity update sets nullable `last_active_at` and refreshes `updated_at` using server time; a removed row is never recreated by activity. Recipient selection includes only `last_active_at > now - 6 hours`, with one captured `now`; null activity is ineligible. Reads detach subscription values before network I/O. Rows whose `updated_at` is older than 90 days are pruned during selection independently of the activity cutoff. Explicit removal is idempotent. Provider 404/410 removes the matching subscription unless its auth secret has since changed. A removed or changed subscription snapshot is rechecked before delivery.

The activity migration removes `thread_ids_json` and adds nullable `last_active_at`, preserving endpoints, encryption keys, origin, retention timestamps, and VAPID identity. Existing rows start with unknown activity and become eligible only after a visible updated client reports activity.

Server restart retains subscriptions and identity, not queued reminders. Delivery is a bounded, best-effort current-App worker, without an outbox, acknowledgment history, durable retry schedule, or replay from saved completions. Only the WebUI App runs this worker; terminal-only Apps do not send push. Browsers must explicitly reconnect if the signing identity changes. [Task notifications](webui/04-workbench-interaction.md#task-notifications) owns user opt-in, cleanup, and browser delivery behavior.

## Shared Browser Drafts

Each existing root Thread has at most one current shared composer row in `webui_draft`, separate from sticky configuration, `HarnessState`, and root-operation receipts. The row stores its draft identity, current content and owner-only options CRDT states, unsent transition time, and last content/options change time. Both states are saved atomically before publication or editing acknowledgment. Presence and duplicate synchronization do not refresh retention. Reconnect, browser reload, and App restart restore the same saved identity and state. [Collaborative conversations](webui/01-collaborative-conversations.md) owns editing, permissions, and Send behavior.

Pre-Thread WebUI drafts are independent owner-only rows in `webui_new_draft`, separate from `thread` so unsent new chats do not pollute Thread listings, search, analytics, CLI history, or Coordinator rosters. Each row uses a non-reusable `draft_` plus 32 lowercase hexadecimal identity as both its resource and CRDT room incarnation identity, and stores its content and options CRDT states, creation choices (`NewThreadDefaults`, Coordinator intent/owner, and ACP option selection) with an optimistic integer `config_version`, sanitized short preview text and live attachment count, unsent transition time, and an immutable promotion marker (`converted_thread_id`, `converted_at`, `conversion_source_id`). Combined CRDT state is limited to 512 KiB per composer. The store overwrites one current row without update history, checkpoint objects, or draft-based execution receipts. After 30 days without a content/options or configuration change, maintenance removes expired `webui_draft` rows and retires `webui_new_draft` rows (including converted redirects), skipping currently attached editors. Explicit Discard and empty-draft collection also retire the row. Retirement clears draft content and creation choices, retaining a tombstone so the identity cannot be created again. A retired draft is unavailable to editors and cannot be promoted. Thread deletion cascades to `webui_draft` and preserves the promotion marker of the original new draft. These fixed limits have no configuration switch.

Thread attachments use the Thread-scoped staging and retained-input lifecycle under `threads/<thread_id>/`. Pre-Thread draft attachments stage under an isolated `drafts/<draft_id>/` namespace with the same per-file limits and path protections. Promoting a new draft copies its bounded ready attachment handles (including dormant undo handles) into the target Thread's scratch area with unchanged attachment identities and metadata before committing the Thread, initial `webui_draft` handoff, and `converted_thread_id` marker in one SQLite transaction, and removes the draft scratch directory only after commit. A retained nonempty composer protects its Thread or draft scratch area from ordinary pruning, including across App restart; active editors retain that protection until detached. Submitted attachments remain retained independently. Once a draft expires, is discarded, or becomes empty and detached, ordinary cleanup applies.

Synchronization saves editing state; it never admits a Run, advances a continuation, or authorizes automatic submission on startup or reconnect. A save failure leaves the prior published state intact and reports an editing error. Failure to save draft consumption after known admission does not turn that admission into rejection: the App returns the accepted receipt and records the cleanup failure. Presence and local unacknowledged edits are not restored by the server. Sharing a data root between independent App processes does not synchronize their live documents.

## SQLite Contract

SQLite uses WAL, foreign keys, a bounded busy timeout, UTC-aware persistence values, and short transactions. A transaction never spans Agent execution, model or tool I/O, Environment operations, a wait, a sleep, configuration-file mutation, or live streaming.

Before migration, the App registers its exact metadata database and `-wal`, `-shm`, and `-journal` paths with the process-local native read guard. Direct Local tools, Host Files previews and downloads, terminal file/image attachments, and ThreadFiles attachment reads and fork source copies must check before opening these files as ordinary content: on POSIX, even closing a read-only descriptor can release SQLite's process-owned advisory locks and allow another connection to remove still-live sidecars. Clipboard file attachments use the same guarded acquisition. Checks include symbolic and hard-link aliases and sidecars created after registration; ordinary project databases are unaffected. Metadata-only operations and size-limit responses that do not open a file retain their existing behavior. Successful connection cleanup releases the registration. Migration and verification workers hold independent registrations until their synchronous SQLite operations close, even if the awaiting task is cancelled. A timed-out disposal or outstanding checked-out connection conservatively retains protection until process exit. The guard prevents accidental lock interference through these reads; file mutations, arbitrary shell or third-party code, concurrent filesystem substitutions, and recovery of an already damaged store are outside its scope.

The conceptual groups are:

| Group            | Representative facts                                                                                                                    |
| ---------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| Configuration    | Accepted generation digest, source/resource digests, and safe diagnostics                                                               |
| Threads          | Identity, parent, metadata version and values, initial state, sticky configuration version, exact selections, and selected continuation |
| Child executions | Execution ID, child Run ID, segment index, saved status, composition, checkpoint, and failure                                           |
| Environments     | Complete Thread/configuration/root binding key and current state reference                                                              |

Resource lookup rows are rebuildable projections of the accepted file generation. They accelerate queries but never authorize edits or survive as an alternate resource definition when the owning file is removed.

One App serializes root admission per Thread and state changes per child execution. Separate local App processes can open the same store, but they do not share root receipts, active tasks, or control and do not take over one another's executions. Thread metadata and Thread configuration updates compare their independent expected integer versions; continuation, child checkpoint, accepted generation, and Environment state selection compare expected references. A mismatch fails explicitly and never overwrites the newer head.

Root and child execution receipts are process-local. Cross-process owners of retained tools, Session bindings, scheduled work and compaction generation use hard OS locks. The OS releases ownership on process exit. Lock-file timestamps determine cleanup eligibility only.

## Session-binding schema cutover

The Session-as-Environment cutover requires all admitted environment work to settle, including retained Shell supervision, before every old App process stops. Migration clears legacy Session recovery hints instead of importing them into current binding heads. It preserves provider state, Thread files, immutable configuration/composition objects and history. The new normalization version accepts unchanged desired files as a new generation with nested Session configuration, leaving historical objects unchanged. Only new-version processes resume execution after migration; this cutover is outside the additive-upgrade behavior below.

## Local storage lock cutover

Stop all Apps using a shared data root before upgrading across the local storage lock cutover. Restart them on the new version. Old Apps rely on on-disk Thread file, checkpoint, and compaction consumer locks that new Apps no longer honor. The cutover changes lock coordination and housekeeping without a database schema migration. Existing objects remain readable.

The background storage task scans lock directories at startup and hourly in batches of at most 4,096 entries off the event loop. After the first batch and the other storage maintenance steps, unfinished scans continue at one-second intervals until the current traversal completes. The sweep skips locked files and gives released ownership files and legacy locks a ten-minute grace period measured from their file modification time. It removes empty retired directories and stops scanning each once it is gone. Live owners hold OS locks only for the owning operation or binding lifetime; stale filenames do not convey ownership.

## Compatible Upgrades Across App Versions

Harness UI database migrations support forward-only upgrades, not schema downgrades.

For compatible migrations, multiple TUI or WebUI processes can remain open while a newer package migrates their shared data root. A database migration revision identifies applied schema changes; it is not a runtime package-version lock. An older App does not require the database revision to equal its bundled head, does not downgrade or stamp a newer revision, and can reconnect when its required tables and columns remain available. An active Run's save is not gated by a package-head comparison.

Startup upgrades revisions known to the package under the existing bounded serialized migration transaction. When the database has a single revision unknown to an older package, that package leaves the migration history unchanged and checks its required table/column surface. Additional tables and columns do not by themselves reject access. Missing required storage, ambiguous migration history, corrupt objects, and real write conflicts remain explicit errors; no in-memory acknowledgment substitutes for persistence.

After migration, startup probes database access with a lightweight query under a 20-second connection/probe budget, then verifies the required schema. This readiness check does not run a full-database SQLite integrity scan; increasing stored data alone must not add such a scan to the probe. Migration-time foreign-key validation remains separate from this budget.

Schema changes preserve the reads and writes of concurrently running supported older Apps. Compatible expansion retains existing columns, meanings, constraints, and immutable payload representations; added fields permit older writers to omit them. A migration's structural startup check is not proof of semantic compatibility. New writers must not publish payloads that supported old readers cannot interpret, and genuinely incompatible changes require an explicit compatibility transition rather than an ordinary automatic upgrade that breaks active Runs. The referenced-checkpoint and codec-2 transition below is an explicit mixed-version compatibility boundary, not a schema-compatible expansion. Historical readers that predate this behavior retain their own startup limitations.

### Non-Expiring Share Links

The schema upgrade preserves existing share grants and their expiry timestamps. Older WebUI listeners can continue to serve finite links against the migrated data root. Before creating the first non-expiring link in a shared data root, upgrade and restart every WebUI listener that serves sharing from that root. Older listeners omit grants with a null expiry from their active lists and cannot interpret those grants during guest access.

### Working Directory Source Cutover

Stop older Apps sharing the data root and back up storage before the first startup that classifies existing Thread directory bundles. The added `working_directory_mode` column defaults to `custom` for inserts that omit it. The migration marks pre-existing rows `legacy`; a reader before classification treats them as Custom. Older Apps can read the table structure but do not resolve follower rows after classification, so mixed-version operation across this semantic boundary is unsupported.

Before accepting disk YAML, the App classifies legacy rows in one transaction against the last accepted generation. Project-bound ordinary and Coordinator roots become Project followers when their saved bundle exactly matches the Project. Same-Project owned workers become Coordinator followers when their saved bundle exactly matches the owner's effective bundle after classification. Other rows stay Custom, including those without an available source or accepted generation. Classification empties the stored bundle only for followers and keeps Thread versions, Runs, and continuations unchanged.

### Browser Binding Cutover

Stop older Apps sharing the data root before upgrading to browser bindings. The migration adds `thread_configuration.browser_bindings_json` and backfills the Host binding for Custom and legacy rows; Project and Coordinator followers keep empty stored bundles. Older Apps neither write that fourth field nor enforce ordered browser selection, and their readers cannot consume Run compositions containing a non-default browser selection. Existing Run compositions retain legacy Host semantics under the original Host gates.

### Usage and Transcript Storage Cutover

Stop every Harness UI App sharing the data root and back up its database and immutable objects before the first upgrade to the normalized usage ledger. Allow free space for the migration's SQLite journal and table rewrites. The forward-only migration preserves usage scope progress, attribution, prior observation order and legacy record bytes; it removes old derived transcript rows. The first eligible read rebuilds an exact-source inspection from verified immutable history. Older Apps cannot read or write this database after the cutover. Restore a pre-upgrade backup to return to the older package.

After a successful upgrade, close all Apps and external SQLite clients before running `a13n-harness-ui storage compact` against the same data root. The command checks disk headroom, acquires the data-root maintenance gate, and uses SQLite's in-place `VACUUM` and integrity checks. Allow up to twice the database size in free space. It leaves immutable objects intact and preserves the database's current auto-vacuum mode. Newly initialized databases use incremental auto-vacuum; existing databases can reclaim free pages through the offline command. Opening a database does not compact it.

Reaccepting unchanged configuration sources reuses their existing immutable object when decoding that object produces the same complete normalized configuration. Compatible input aliases do not justify rewriting stored bytes, changing the source digest, or replacing indexes. Different normalized content under the same source digest remains an integrity error, and selecting an earlier accepted generation still requires the ordinary compare-and-select check. Harness UI normalizes the historical Model-characteristic spelling `context_window` to `context_window_tokens` at its shared input boundary, including source configuration, accepted generations and nested Run composition recipes. If both names are present they must agree, including value type; conflicting values are rejected. Core Harness accepts only the canonical spelling.

Stored pending requests and accepted deferred input retain complete Harness `DeferredToolCall` records: model call, target call and stable target identity. Interaction surfaces show target names/arguments and submit target call IDs; history uses the model call IDs. The [Harness deferred format transition](../a13n-harness/07-tool-execution.md#approval-and-deferred-calls) is an explicit compatibility boundary for objects containing pending or accepted deferred records. Resolve those waits and incorporate their input before upgrading; unsupported older arrays fail typed validation without rewriting stored objects. Other continuation data retains its existing representation.

Typed immutable payload readers tolerate unknown fields in the decoded model tree rather than treating additions or retired fields as corruption. Configuration resources retain their existing opaque-extra serialization, including fields that participate in normalized-content comparisons. Embedded message and provider-state codecs keep their own compatibility rules. Added or retired fields alone do not make a snapshot incompatible. Reads do not rewrite the stored object or its digest. Required fields, known-field types, schema/codec versions, object integrity, and identity relationships remain validated; authored configuration and new request validation keep their own policies.

An incompatible typed object emits a warning identifying its kind, object digest, schema/codec versions, and expected payload model. Diagnostics include a bounded list of schema-owned field locations and validation error types plus the total error count; arbitrary mapping keys are masked. Payload values, dynamic validation messages, and exception contexts are not logged. This evidence does not relax integrity validation or authorize deletion of the object.

Mixed-version access does not share live execution ownership or remove compare-and-select conflicts. Two Apps independently running the same Thread can still conflict on its selected continuation; schema compatibility never permits overwriting that newer continuation.

## Thread Files and Automatic Scratch Cleanup

The App owns a lazily created file area for each existing root or child Thread, keyed by its Harness-generated Thread ID. It introduces no pre-Run session identity. Under the data root, `threads/<thread-id>/tmp/` holds disposable working files and staged uploads; `threads/<thread-id>/attachments/` holds retained submitted inputs. These paths are not Project roots, continuation objects, or a separate resume authority. Runs and process restarts reuse the same Thread file area. Archive, terminal navigation, normal Run completion, and App shutdown do not delete it.

For every root and asynchronous child Run, the App supplies the current Thread mount's `tmp/tool-results/` as the Harness tool result directory. Oversized tool output never uses a Project's `.a13n/tmp/` in App-prepared Runs. These files retain the [Harness Run-private spill lifecycle](../a13n-harness/07-tool-execution.md#dispatch-retry-and-results): normal Run cleanup removes only owned leaves, while any residual files remain eligible for Thread scratch pruning. The surrounding Thread file area, ordinary scratch files, and retained inputs are unaffected.

For context recovery, the App supplies the Thread mount's `history/` directory as retained history storage. It is outside disposable `tmp/` and survives normal Run cleanup, restart and scratch pruning. Harness publishes a reference only after a successful best-effort write and usable reader check; unavailable files never block reconstruction. The selected continuation carries the replacement history and allowance marker. Recovery warnings remain visible in live and saved transcripts after success and require immediate root-cause investigation. These files remain subject to the actual selected Environment's lifetime and are historical evidence, not checkpoints.

An upload is staged under a unique Thread-scoped handle with its normalized original name, media type, and byte count. Different uploads with the same name do not overwrite one another. Submission promotes referenced files into retained storage before scheduling the Run. Promotion is idempotent for an already retained handle. Admission failure or a process interruption may leave an unreferenced retained file; cleanup favors retaining that file over deleting an input potentially referenced by execution. Submitted image bytes also enter native Harness input and selected checkpoints. Only a selected continuation restores conversation history; a retained upload does not prove that its submission completed.

Thread image uploads accept PNG, JPEG, WebP, GIF, AVIF, BMP, TIFF, HEIC, and HEIF. Staging validates the decoded format and pixels, with limits of 10 MiB and 32 megapixels per image, then retains the original bytes and detected media type. Model-attempt conversion follows [Harness image preparation](../a13n-harness/16-input-model-and-output.md#request-and-history-filters).

Attachment metadata readers ignore additive display fields while retaining identifier, byte-count, file-type, and content-size checks. Promotion moves the unchanged metadata file rather than rewriting away unknown fields. Ordinary uploads omit absent source provenance instead of writing `source: null`; captured-source provenance retains its own validation. Invalid known metadata or changed content remains an attachment-local error, not a global configuration failure.

Automatically converted [long-text inputs](05-runtime-subagents-and-surfaces.md#long-text-input-files) use the same retained attachment storage. Conversion occurs during entered-Environment input preparation, or before steering enqueue, and retention completes before any model-visible reference is published. Selected checkpoints retain references rather than the original inline text; complete UTF-8 text remains available through the Thread attachment reader. Attachment storage alone never establishes that execution or steering delivery succeeded.

The scratch step of background storage maintenance expires idle `tmp/` trees. Thread scratch defaults to three days of inactivity (`StorageSettings.scratch_retention_seconds`); pre-Thread draft scratch defaults to 30 days. Attachment operations and workspace preparation refresh `tmp/` modification time. Maintenance also checks nested modification times so a fresh tool write can keep an older tree. Active local root and child Runs, retained tool invocations, local file operations, and retained draft IDs prevent expiry. Independent App processes observe on-disk modification times and durable drafts; they do not share active file-use state.

Scratch pruning never deletes retained attachments, recovery history files, SQLite rows, immutable objects, Project files, or external symlink targets. A discarded staged upload can expire; reading its old handle then fails explicitly. Surfaces do not treat a host path as a portable upload identifier or implement their own deletion policy. Important generated results belong in an explicitly chosen durable destination, not scratch storage.

## Retained Background Compaction

The App retains at most one unsettled native `CompactionOperation` per root Thread. SQLite stores its immutable input and `running`, `ready`, or `failed` generation outcome separately from execution checkpoints. Host settlement records a timestamp and one disposition: `applied`, `skipped`, `cleared`, or `expired`. Operation identity is independent of Thread identity; settled rows do not block admitting new work before pruning. Generation completion conditionally replaces only the same still-running, unsettled operation. A ready result becomes visible to the current Run only after persistence succeeds. Persistence retry reuses the generated outcome without another model call. If publication remains unavailable after observation retries, a foreground waiter reports the persistence error instead of waiting indefinitely or requesting another summary. The unpersisted outcome remains private for later publication attempts.

An active Run consumes a persisted ready result at a native safe boundary. A later Run restores it alongside the selected checkpoint and current input through Harness's native compaction-result input. Completion alone neither rewrites an idle checkpoint nor starts a synthetic Run. The transaction that selects a checkpoint also settles the operation whose identity and basis match its native applied or skipped marker. Failed checkpoint selection rolls back settlement and retains the result. Preparing a marker or restoring a result does not consume it; there is no separate post-commit acknowledgement.

Context clearing marks the unsettled operation `cleared` in the same transaction that selects cleared state, fencing late completion. Fork creates a distinct Thread identity and copies no pending operation. A failed operation remains observable and suppresses background resubmission. Harness's [compaction decision](../a13n-harness/09-context-and-memory.md#background-execution-and-result-application) selects synchronous recovery when compaction remains necessary, using the same rules in the active Run and later Runs. Successful recovery records a matching native skipped marker; checkpoint selection atomically settles the old failure. After process loss, the App marks running work interrupted only after acquiring its released OS ownership lock. Another live App's ownership prevents that transition. Restart restores ready results and never replays interrupted background generation; the next Run can recover synchronously under fresh Run authority.

The compaction step of shared storage maintenance expires unsettled operations older than seven days by default (`StorageSettings.compaction_retention_seconds`) and prunes settled rows in bounded short transactions. Root execution registers a process-local consumer for its Thread from first observation through checkpoint completion. Expiry checks local consumers and attempts to acquire the generation ownership lock before its conditional update. The lock still protects live generation and pending publication across Apps; consumers in another process do not extend result retention. Runtime observations read durable unsettled state, and maintenance retries failed cleanup on a later pass.

Expiry discards regenerable background work while preserving selected checkpoints and conversation history. An active Run retains failure suppression; an expired idle failure no longer suppresses a later Run's new background attempt. Later compaction uses current history, limits, and authority. Explicit clear and checkpoint settlement retain their own semantics even while another App is using the Thread.

Detached model calls use fresh Model resources and current credentials under the captured composition. Each operation owns an independent usage scope attributed to the originating accounting Run and Agent. Foreground and background requests share admission reservations and observed token/cost ceilings. Accounting resume reuses live reservations or restores persisted contributions from both scopes; it does not reset the budget to an older execution checkpoint. The ordinary usage persistence coverage and unknown-outcome rules continue to apply.

App shutdown stops new admission, cancels generation, and joins outcome publication before closing Model collaborators and storage. If storage remains unavailable through final publication retries, the outcome is logged as unpersisted and is never advertised as ready; later recovery treats its retained running row as interrupted.

## Observed Thread Usage

SQLite persists each single-writer `usage_id` independently of execution checkpoint selection. The scope stores its identity, last acknowledged sequence, tool-call count, coverage and observation time. Each contribution retains its first ordinal within that scope and its losslessly compressed record. Harness reports changed contributions through `UsageDeltaReporter`; scope progress, contributions and the analytics index commit atomically. Retries may overlap accepted progress. Gaps, owner changes and conflicting facts fail without acknowledging progress. Full snapshots reconcile terminal results and seed recovery when the selected checkpoint is ahead of the ledger.

A normal submission, fork, or HITL-answer successor starts fresh accounting without deleting past consumption. A graceful restart overlays the latest matching accounting onto its selected execution checkpoint, then explicitly resumes the original usage scope. An older execution checkpoint cannot roll accounting back. A legacy checkpoint with no usage namespace remains recoverable with a fresh accounting scope and retained historical facts; malformed or conflicting snapshots do not use that compatibility fallback. Equal snapshots are no-ops, later sequences retain observed contributions and immutable attribution, and conflicting facts fail explicitly. Goal continuation uses the scope identity and baseline so a cumulative resumed snapshot is not added twice.

Records are scoped to the root Thread family. Model record identity deduplicates repeated reports and terminal reconciliation. Provider identity is `(provider, product, usage_id)`, independent of Run attribution: the same receipt is counted once per family and attributed to its first observation. A provider receipt with changed usage is an explicit integrity error; a model contribution can refine its cumulative observation only within its owning scope. This observational ledger is not an invoice, execution journal, or authority to replay effects.

The root Thread usage projection distinguishes root-agent records, inline/asynchronous descendants, and their combined total. It sums individual committed records, never the already-inclusive root RunUsage plus child totals. Cached and audio token counters are subsets, not additions to input/output totals. Known model USD costs and provider costs in each reported currency remain separate; missing costs remain unknown. Bounded model breakdowns disclose omitted groups. `model_scopes` supplies root, descendant, and combined totals per selected Model resource (32 named models plus Other); `groups` supplies at most 128 model/agent/owner/source intersections, with an `other_groups` subtotal for omitted details. Each group also lists up to 32 distinct response model names for inspection. Auxiliary models belong to the calling Agent's scope and are not a third additive owner. Older projections can omit these additive fields; readers retain existing totals and label unavailable attribution rather than failing. Current primary model records use source `agent`; unknown pricing remains unknown and provider receipts remain separate without inferring model facts or backfilling prices. Latest-root context queries exclude auxiliary sources and requests with unavailable usage before selecting the newest record, without treating an absent source as primary attribution. The latest 32 observed Runs group unique contributions by native Run ID and agent instance; older Run contributions remain in totals. Run grouping uses each contribution's original Run and Agent attribution, even when a new runtime Run resumes its scope; it is not a second execution or billing authority. Queries flatten legacy facts and latest snapshots, deduplicate stable contributions, and execute all aggregate reads against one SQLite read snapshot. They never reuse a process-local append-only high-water cache for mutable scope rows. No database session spans rendering or external I/O.

For each Thread usage scope, `unknown_cache_reads` and `unknown_cache_writes` independently count observed ACP turns with usage totals but without the corresponding cache count. Legacy ACP zeroes without the original counter have unknown coverage; positive historical counts remain usable. `tokens` retains the sum of known counters. The scope’s cache rate divides cache-read tokens by input plus output tokens when the denominator is positive and no recorded ACP contributions lack cache-read counts.

Harness UI binds catalog prices to the optional provider-qualified `base_model` captured for the Run, using the configured route when omitted. Model transport always uses the configured route. Chat model breakdowns group by resource identity and show the configured display name when available. Each model call uses its own selected recipe ID, including review, media understanding and compaction. Gateway response names remain diagnostic.

Observed ACP prompt usage carries the Host's [base-rate catalog estimate](14-agent-client-protocol.md#outbound-acp-in-local-chats) when available. Reported cache counts are accounted for as non-additive input subsets; the ledger preserves the peer's raw counts and coverage even if the cache counts exceed input. The estimate alone uses clamped subsets, any separate reasoning-output rate, and a single-request approximation for any per-request fee when clamped usage is positive. Existing ACP records keep their original prices or unpriced state.

Coverage starts with the first persisted observation; replacing a scope retains that time and advances its observed-through time. No record means unavailable coverage, not proven zero lifetime usage. Pre-ledger history and usage never observed after a crash are not backfilled from messages. While work is active, totals are recorded-so-far; context occupancy and subscription limits are separate projections.

### Consumption Analytics

Consumption analytics reads the same retained ledger across all root families, including archived Threads, Memory, Live, projectless roots, and Coordinator workers. Each worker is its own root family; navigation visibility does not select accounting scope. A root filter includes its inline and asynchronous descendants and auxiliary model calls. Project attribution uses the root's current configuration, so moving a Thread moves its historical consumption. An unavailable Project retains its identifier; global Memory and Live belong to the projectless scope.

Analytics deduplicates model contributions by `(root_thread_id, record_id)` before applying response-time or selected Model filters. UTC daily buckets contain the latest saved cumulative contribution assigned to its response date, including timestamp refinements; they are not streaming increments or observation-day deltas. Metadata, scope selection, and facts share one SQLite read snapshot. The selected recipe identifies both the Model resource used for analytics filters and the configured route used for the chat model breakdown. Chat groups use the catalog’s provider-qualified model name when recognized, or the configured provider and model otherwise. An upgrade recovers earlier mappings from saved Run compositions. A missing capture retains the recorded recipe ID. Records without a selection use the reported provider/model tuple.

The response-date index is derived from the retained ledger. New observations and corrections update both atomically. After an upgrade, the first analytics read finishes any pending historical backfill before returning totals. Interrupted backfill resumes without counting contributions twice.

Summary and daily totals cover every matching record, independently of group pagination. Total tokens equal input plus output; cache counters remain subsets. Costs aggregate with Decimal and serialize as decimal strings. A missing cost stays unknown, a known zero stays zero, and mixed coverage exposes the known USD subtotal plus unknown-record count. Provider receipts and their currencies remain in Thread usage details. Coverage timestamps describe matching retained observations; empty coverage cannot establish zero lifetime consumption. Historical prices remain as recorded.

## Thread Metadata Head

Each Thread has one mutable metadata head containing `version`, nullable `title`, `archived`, nullable UTC `archived_at`, `starred` (default false), and nullable `pinned_at` (exposed as `pinned: bool` plus `pinned_at`). A metadata mutation compares its required expected version, changes supplied fields in one short transaction, and increments the version once. Omitted fields remain unchanged; explicit null is invalid for archive, star, and pin flags. A no-op retains the current version and existing `pinned_at`. Metadata changes update `updated_at`, independently from configuration and continuation selection, without changing navigation `touched_at` or conversation `activity_at`.

Stars are shared instance metadata displayed within the Thread's current Project, not private browser preferences or Agent continuation state. Pins are shared instance metadata surfaced in a global sidebar **Pinned** section across Project, Status, and Recent navigation, ordered newest-pinned first (`pinned_at DESC, thread_id DESC`) without shifting on ordinary message activity. Ordinary roots and Coordinators can be starred or pinned, including during active execution; workers and child Threads cannot, and reserved Bot, Live, and Memory Threads cannot be pinned. Archiving retains star and pin state while hiding the conversation from ordinary and pinned navigation; restoring reveals it again. Forking a pinned Thread creates an unpinned copy. Checkpoint publication and unrelated metadata edits preserve both stars and pins.

Metadata compare-and-select prevents a stale surface from silently overwriting a title, archive, star, or pin change. Process-local active status is not stored in this head. Root archive admission additionally checks current-process activity; another process remains an ordinary concurrent writer and is handled by the metadata version rather than a liveness protocol.

## Permanent Thread Deletion

An instance owner can permanently delete an ordinary root Thread, whether archived or unarchived, together with its recursive asynchronous child history. Deletion compares the root's expected metadata version and removes the family identities, mutable heads, inspection/work/usage records, child execution segments, compaction indexes, and Thread-scoped share grants in one short writer transaction. Deleted consumption records leave retained usage totals. The same transaction records each removed identity in `deleted_thread`, keyed by `thread_id`. These records have no foreign key to live Threads and remain as permanent deletion evidence; deleted identities cannot be reused. There is no restore operation.

The App serializes deletion with current-process root admission and checkpoint publication, and rejects active root, child, or retained tool execution by default (`stop_active=false`). Live, Bot, and Memory Threads remain reserved; child history is deleted through its root. Deleting a Coordinator with any owned worker, including archived workers, requires explicit worker-deletion confirmation matching the current owned-worker set digest (`GET /api/threads/{thread_id}/deletion` previews total and archived worker counts, active root/subagent/tool counts and items, and the digest). Confirmed deletion with `stop_active=true` validates the expected version and digest before reserving target roots against new admissions, Coordinator follow-ups, and completion deliveries, cooperatively cancels active root runs, child executions, and non-terminal retained tools within a bounded stop window, and fails without deleting any Thread if work does not settle in time. Once idle, deletion serializes and validates inactivity across the target and every owned worker root and removes their families atomically; unconfirmed calls or concurrent worker-set changes fail without deleting any Thread. Deleting an individual worker removes its ownership edge and preserves its Coordinator.

After the transaction, the App closes local shared drafts and suppresses automatic completion input. It attempts to remove each deleted Thread's file area, waiting for local file operations and preserving symlink targets. Cleanup failures remain diagnostic and do not restore the Thread. Project roots, remote Environment files, and independent forks remain intact. Root checkpoints and their exclusively owned payloads become eligible for background reclamation after deletion. Shared display segments and composition objects remain retained so independent forks stay readable. Deletion is not secure byte erasure or general object-store garbage collection. Current-process execution checks do not establish distributed liveness.

Checkpoint reclamation bounds the number of unretained checkpoints inspected per maintenance pass and resumes the scan on later passes. Ownership filtering decodes only the fields needed to identify a possible deleted owner, avoiding full conversation reconstruction for retained Threads. These unverified hints can skip work but never authorize deletion: matching candidates still require complete object and typed-payload verification, checkpoint ownership checks, and protection of selected and restart-retained references. The scan cursor is process-local; restarting the App may revisit candidates.

## Thread lifecycle retention

The [accepted retention policy](01-configuration-and-resource-catalog.md#chat-retention) archives idle root Threads and permanently deletes eligible archived roots through the ordinary App deletion flow. The inactivity clock is the latest of `created_at`, `activity_at`, `touched_at`, and `restored_at`. Metadata edits other than restore, read-model repair, and background warming do not reset it.

Archive records UTC `archived_at` on the transition from open to archived, including manual archive. Repeated metadata patches preserve it. Restore clears `archived_at` and records UTC `restored_at`. This restarts inactivity without changing navigation `touched_at` or conversation `activity_at`. Existing archived rows receive an upgrade timestamp and a minimum seven-day grace window. Automatic archive starts a fresh deletion countdown; it cannot produce same-pass deletion.

Both phases protect preparing, running, settling, editing or delivering work, planned restart, a pending deferred request, a missing selected read model, active Goals (including waiting), and non-terminal or undelivered retained tools. A nonempty shared draft stays protected until sent or cleared, including after the normal empty-draft cleanup horizon. Pinned and starred chats, open `needs_human` Inbox items, active direct share grants and chats with enabled or paused attached schedules are retained. Bot, Live, Computer, Memory, App and schedule-generated roots retain their own lifecycle policies.

A Coordinator and its workers archive as one family when the last activity across the family passes the inactivity threshold and no member is protected. Remaining open members transition in one transaction. An archived Coordinator family is eligible for deletion only after every member is archived and the latest archive timestamp has passed its grace period. Member changes, restore or a protection hold the family. Under an unarchived Coordinator, an eligible worker can archive or expire independently while its Coordinator is operationally idle and has no pending delivery dependency. This applies to manually archived workers too. Its deletion removes only the worker's ownership edge and its own descendant history.

A persisted latest execution in `preparing` or `running` protects the root and also blocks rolling retention of its workers. Maintenance applies this guard in the writer transaction across App processes. The saved status remains a conservative retention guard until the execution record changes; it does not provide live control authority.

Startup and hourly maintenance prefilter candidates in SQLite and plan them by family in batches. Before applying a plan, the App checks local Run admission and settlement; the short SQLite writer transaction rechecks the accepted generation, restart snapshot, family membership and versions, clocks, and durable protections. The sweeper does not request stops. Committed deletions record a tombstone for each removed Thread identity. File cleanup targets private directories by tombstoned ID, does not traverse symlink or junction targets, and retries unfinished removals in later maintenance without touching forks or project directories.

Before enabling automatic retention, stop and upgrade every App process that shares the data root, including when using the defaults. Older Apps can change archive state without maintaining the retention timestamps and can expire old nonempty drafts under the previous policy.

## Thread Configuration Head

Each root or child Thread has one mutable configuration head:

```python
class ThreadConfiguration(BaseModel):
    version: int
    project_id: str | None
    agent_source: AgentSource
    environment_profile_id: str
    harness_plugin_ids: tuple[str, ...]
    environment_run_extension_ids: tuple[str, ...]
    mcp_server_ids: tuple[str, ...]
    private_network_access: Literal["deny", "allow_local"] | None
```

`agent_source` is the discriminated root or child Agent source owned by [Projects, Threads, and Environments](04-projects-threads-and-environments.md#sticky-thread-configuration). A null `project_id` records a Thread without a Project and is preserved across restart and child creation. The SQLite upgrade rebuilds the Thread configuration table with a nullable Project column while preserving existing rows and references; no existing Thread is reassigned. It uses the normal serialized migration transaction. Readers that require a non-null Project cannot interpret projectless Threads; revision equality is not a substitute for that payload compatibility boundary. The lists are exact ordered enabled selections. Resource lists contain no inheritance marker. A null `private_network_access` inherits the composition default. The SQLite upgrade adds a nullable, checked column, so existing Threads begin without an override. Every non-empty update compares the caller's required expected version, commits all changed axes, and increments `version` atomically. A no-op can retain the version.

An admitted Run records the Thread configuration version and accepted generation it captured. A later update is valid and affects only later admissions.

The `acp_agent` discriminator stores the external `acp-` resource ID with a null default Model. The SQLite upgrade expands the source-kind constraint and preserves existing heads and references.

## Immutable Publication

Immutable values are canonical, bounded, typed, and content-addressed. The restart-bound `process.max_object_bytes` setting limits each complete uncompressed object on publication and read. It defaults to 256 MiB and accepts 1 KiB through 1 GiB. This is not a Thread disk quota or a model-context budget; retained display history remains reachable from the selected checkpoint after context compaction. An oversized publication reports its actual byte count and configured limit without truncating the payload or advancing the selected reference. Lowering the limit can make previously saved larger objects unreadable until the limit is raised again. Publication follows:

1. serialize and validate the complete payload;
2. write a uniquely named file under the same storage root;
3. atomically publish the digest-derived destination;
4. select its digest in a later short SQLite transaction.

There is no cross-store transaction. A crash can leave an unreferenced object, but no selected reference intentionally points to an unpublished object.

Checkpoint publication preserves mapping insertion order throughout the payload, including structured tool arguments and results in native message history. Providers can render those mappings into model-visible text; semantic JSON equality alone does not preserve the prompt prefix. Initial-state, root-continuation manifest, continuation-state, and child-checkpoint objects use payload codec `2`: envelope keys remain sorted, while payload mapping order is retained and participates in the logical digest. Finite-JSON, compact encoding, integrity verification, size limits, and atomic publication remain required. Other object families retain codec `1` and its recursively sorted payloads.

Readers accept both payload codecs and verify each using its own encoding. Existing codec-1 objects and their references are not rewritten; mapping order already lost in those objects cannot be recovered. Subsequent checkpoints preserve the restored order and newly produced history. Before starting a codec-2 writer, stop and upgrade every App sharing the data root. Readers supporting only codec `1` cannot open new codec-2 checkpoints: mixed-version access with those Apps and downgrading after such publication are unsupported. No SQLite schema or portable `HarnessState` format change is required.

## Run Composition and Continuation

An external ACP continuation stores the session ID and lease digest in the `a13n.acp` Harness state namespace once session setup succeeds. Authored input and the final reply segment provide native-shaped history for summaries; the display archive carries the ACP event transcript. Accepted cancellation preserves the session identity and partial reply. A later process uses the saved ID only when the digest matches and resumes or loads it through the protocol. The resident connection itself is process-local.

A resolved Run composition captures one complete effective configuration without live collaborators. Root and child checkpoints record its composition reference. New root continuations use a version-2 manifest with physically separate native state and display objects. Conceptual schema:

```python
class ReferencedContinuation:
    schema_version: Literal["2"]
    checkpoint_id: str
    harness_release: str
    run_composition: ObjectRef
    native_state: ObjectRef
    display: ObjectRef | None
    excerpt: ConversationExcerpt
    deferred_requests: DeferredToolRequests | None
    accepted_input: StoredDeferredInput | None
    memory_cursors: dict[str, str | None]
    created_at: datetime
```

The `continuation-state` object contains the complete native `HarnessState`; the `continuation-display` object contains the display archive, including its revisable tail. Both carry the manifest's checkpoint identity. Neither payload is embedded in the manifest. The outer immutable-object schema remains version `1`; the manifest payload version is a separate compatibility axis. Child checkpoints retain their independent native-state contract and can reference the same display format.

```mermaid
flowchart LR
    Head[Selected Thread continuation] --> Manifest[Version-2 manifest]
    Manifest --> Native[Owned native state]
    Manifest --> Display[Owned display root]
    Display --> Directory[Immutable directory pages]
    Directory --> Page[Immutable body pages]
    Display -->|Small tail| Page
    Page --> Content[Referenced field values]
    Display --> Parser[Internal parser continuation]
```

The composition reference explains which Agent, Project roots, Capability, Harness Plugin, Content Plugin snapshot, MCP, Provider, and Run Extension behavior produced the checkpoint. It does not constrain the next Run to use the same composition.

### Pending WebUI Prompt

Admission of a human WebUI Send records its `preparing` execution and one `thread_pending_prompt` row in the same SQLite transaction, before the operation starts or the submitted draft is cleared. The row belongs to the Thread, cascades on deletion, and stores the execution ID, selected continuation ID, and a bounded authored payload: ordered text and retained attachment references, source ID and expected composer indices, selected mode and skill references, author scope, and replay safety flags. Prepared instructions, expanded App context, attachment contents, and draft CRDT updates stay outside the payload.

Selecting new history for the same execution deletes the row only when a newly frozen ordinary input group for its source ID contains every expected composer index. Otherwise selection updates the row’s continuation ID in the same transaction. A partial group or uncertain dispatch disables replay. Clearing or rewinding context removes the old row; admission of a WebUI message edit atomically installs its replacement. Non-human admissions preserve the row. If another execution replaces the last execution or advances the continuation, the old prompt stays available for recovery without Retry.

A process can reopen this record for display without re-admitting the prompt. A foreign `preparing` or `running` execution projects as `unknown` and cannot be retried from the record.

### Display Storage

Root and child display storage uses the shared Stream Protocol `Item` and `ContentRef` contracts. Harness producer observations feed the display fold before external stream consumption, preserving captured items through handoff and compaction. Display is inspection data; `HarnessState` remains the execution authority. The two payloads are published before their owning manifest is compare-and-selected.

Durable capture omits new completed observation items named `a13n.shell.status`, `a13n.harness.usage`, `a13n.harness.invocation`, `a13n.harness.lifecycle`, `a13n.harness.tool`, `a13n.harness_ui.checkpoint`, and `a13n.pydantic_ai.*`. Capture and conversation windows also omit inline `a13n.harness.context` observations except `environment_changed` with `kind: availability_changed`. They retain context observations whose values were omitted or externalized. Live publication and replay retain these observations, and SQLite usage records own saved usage. The captured copy assigns dense ordinals from its original first ordinal. Loaded items, explicit run boundaries and failures, input receipts, and presentation items retain their storage semantics.

`ContinuationDisplay` payload version `3` binds its root to the checkpoint identity. The root carries the next ordinal, prefix offsets, work anchor, ordered directory ranges and revisable tail. The tail retains the frozen `StreamPosition`, pending response and private parser reference. Small tails keep their directory inline.

One level of immutable directory pages holds body page references, input keys, turn overlays and logical projection boundaries. Each directory page holds at most 128 turns and 256 KiB of encoded payload. A page can contain several seals or part of one seal. Body pages retain their inclusive ordinal and optional legacy row ranges, with at most 128 items and 256 KiB per page.

Ordinals are dense within a lineage. A visible input establishes a stable work anchor for subsequent items; page boundaries do not create turns or change their work anchors. Turn overlays retain absolute input, end, final and output ordinals, compact previews, timestamp, duration, schedule origin, cross-thread message classification (`thread_message`) and steering count where known.

A writer retires a contiguous finalized prefix from an already selected checkpoint. Pending and suspended responses, active requests or tool-image items, and other revisable items stay in the tail. Fork publishes fresh owned native and display wrappers and shares immutable pages and values. Rewind keeps earlier sealed pages and rewrites the page crossing the cut. A changed tail can publish new chunks; identical pages and field values reuse their content-addressed objects.

Display pages and content objects use integrity-checked Zstandard and the mapping-order-preserving codec. Values larger than 16 KiB can be stored independently with up to 2 KiB of preview and an item-local `ContentRef`. Full assistant and child final text, tool values and applied edits are lossless within the configured object size limit; an oversize publication fails and leaves the prior selected checkpoint intact. Tool images, long-text attachments and verified App snapshots retain their dedicated stores. Private compatibility fields and parser continuations are not public content references.

Large ACP tool values retain an inline header with identity, status, nesting, peer-session references and bounded source locations. ACP observations and native summaries retain their structured headers, with checklist entries or up to 1 KiB of UTF-8 preview per text field. Structured previews fit within 4 KiB of encoded JSON; item-local references address the complete values. Oversized child-scope identifiers retain a bounded display identity, and a private scope edge is sufficient to withhold the item from guests.

Released inline continuations, version-1 linked archives and version-2 display payloads remain readable. A version-2 upgrade repacks the directory and reuses the body and content references. Conversion normalizes legacy observations to display items without rewriting old bytes. It retains private message/part coordinates, attributes retained failures to their recorded Runs, and marks missing timestamps unknown. Old records without completion evidence do not establish a successful final. New referenced continuations do not write a sparse `conversation_json` or retain the UI display Capability entry in native state. Stop and upgrade all Apps sharing the data root before enabling the new writers; older Apps cannot load newly selected version-3 display payloads.

Successful terminal selection marks the final root response's compact item IDs. It does not modify native model messages. Checkpoints, failed, cancelled, and suspended results do not establish final responses. A turn begins at an ordinary visible input request; its steering, context replacement, and input-free resume remain in that turn. Multiple input parts and attachments in the same request do not create additional turns. A later continuation of the same turn makes an earlier final response insufficient to establish current completion. Older history without recorded completion remains inspectable but is not automatically classified as successful from its last assistant text.

The complete suspended continuation owns deferred requests. Surface projections use the selected continuation digest as an opaque continuation ID and never expose the object reference or native request value. A deferred response compares that exact selected reference and reconstructs its complete native request/result pair in memory; derived query data cannot authorize or reconstruct execution.

Root continuations and child checkpoints retain an optional accepted deferred input alongside `HarnessState` until native history incorporates it. This input contains native `DeferredToolRequests` and `DeferredToolResults`; native tagged returns preserve arbitrary JSON, failures, content, and metadata without a separate result codec. Publication uses the Run's current pending accepted input and removes already incorporated results. It never reuses the original admission envelope after the Run has consumed it or replaced its history. Restore supplies the remaining batch with `recovery=True`: external facts and explicit denials survive, but an earlier positive approval never authorizes replay. Current tool-recovery and approval policy still applies. This is part of one selected continuation, not an input queue or a promise that admission alone is durable. Missing accepted input means no additional retained batch; no SQLite migration is required.

Before each normal root model request, Harness UI exports the complete canonical `HarnessState` after pending input and context transformations have been applied, publishes a continuation using that Run's captured composition, and compare-and-selects it against the current expected reference. This saves the initial authored input before model output and consumed steering before the following request. Nested compaction/helper model histories cannot select the root Thread head. These are complete Agent State checkpoints, not partial AG-UI event snapshots, an input journal, or a durable work queue. Admission alone, preparation failure before this boundary, and accepted but unconsumed steering do not establish saved input.

Every successful checkpoint advances the expected reference for subsequent request-boundary and terminal saves. Publication and selection complete under cancellation shielding; a failed selection does not advance the expected reference or emit a success marker. The native live stream emits a checkpoint marker only after selection succeeds, ordered after the input represented by that checkpoint and before the following model output. The marker includes the frozen display position, not the later notification's position; concurrent child output after the freeze remains provisional. This marker is a process-local display cutover hint, not another persistence authority.

Harness UI also publishes every available valid terminal `HarnessState`, including failed and cancelled results, and compare-and-selects it against the latest successfully selected reference for that operation. After an unexpected exception or external cancellation, it attempts to export the Harness-retained shutdown checkpoint and publish it under cancellation shielding before propagating the original error. Saving a checkpoint does not turn failed or cancelled execution into success and never automatically replays input or effects. Deferred requests accompany only a suspended result. If export, publication, or selection fails, the prior or concurrently selected continuation remains current and the save failure is diagnosed independently. Root receipts, input, partial output, live AG-UI events, Environment files, and child display never synthesize a continuation.

### Run-Local Checkpoint Retention

A root Run remembers only its latest successfully selected checkpoint in process memory. Request-boundary recovery remains enabled. After a new immutable checkpoint is published and successfully selected, the Run removes its own superseded checkpoint. Publication or compare-and-swap failure leaves the previous checkpoint intact. Failure to read or unlink a superseded object during cleanup is diagnostic only and does not undo a successful selection. Each version-2 checkpoint exclusively owns its native-state and display-archive objects: a fresh checkpoint identity participates in both payloads' content digests, even when their content is otherwise unchanged. Replacing a same-Run checkpoint removes its manifest and owned payloads under the event-loop-local checkpoint lock for the Thread. Fork loads both payloads under the source lock and republishes them with a fresh checkpoint identity; it shares only the retained immutable display prefix. Selected readers hold that lock through resolution of the payloads they need.

The next Run starts with no replaceable checkpoint. Its same-Run cleanup does not remove the earlier Run's final state. Across Runs, only the currently selected continuation, latest successful completion, and other durable roots guarantee retention. An earlier Run's final checkpoint can be collected once it is unreachable. Archiving or clearing context does not create a separate retention root. Retained display prefixes can outlive superseded native checkpoints.

The App serializes, verifies, and publishes immutable checkpoint payloads before taking the Thread's local checkpoint lock. Selected continuation reads, head selection, and superseded-object removal coordinate on that lock within the App's event loop. Across processes, SQLite compare-and-swap owns selection. Selected readers recheck the durable reference if object loading fails, so a superseded selection reports a conflict. Database transactions end before object I/O, and checkpoint locks end before model or tool execution.

### Checkpoint Object Collection

The App runs checkpoint collection during startup and hourly storage maintenance. A short SQLite snapshot supplies Thread initial state, selected and latest-completion checkpoints, selected child checkpoints, retained child outcome displays, unfinished Schedule occurrence continuations, and planned restart references, including consumed batches. Filesystem work starts after the read transaction closes. A mark follows verified edges from these roots. Leaf references are checked for file presence and type without decoding their payloads. The collector opens no unreachable payloads. A process-local cache reuses verified edges only while their file identity matches.

Collection manages continuation manifests, their native-state and display payloads, display segments, and child checkpoints. It considers a managed file only after 24 hours since publication or reuse, and only after two completed marks observe the same file modification time as unreachable at least one hour apart. An atomic local candidate file preserves the first observation across restarts. An intervening reachability or modification-time change resets eligibility. This is a bounded protection window for detached history readers, not a lease on an object after a process has held an unrooted source for longer than the window. The normal Run CAS still rejects stale selections.

One collector per data root sweeps in bounded batches and attempts manifests before their payload families. It rechecks the roots before each batch and before completing an observation with no eligible files. A change pauses deletion while the collector traces the new roots and withdraws newly reachable candidates, including indirect dependencies. Files observed as reachable stay protected for the rest of the pass.

A same-Run replacement can remove a checkpoint during marking. The collector checks whether the failed root is still selected anywhere in the durable snapshot. A failure confined to a retired root allows collection to resume after the current graph verifies. An unavailable durable root or invalid reachable dependency stops further deletion. Diagnostics identify the failing stage and error type without recording object contents or paths.

A small OS file lock pairs each final age check and unlink with old-object reuse; ordinary object reads take no GC lock. A missing file or transient Windows sharing violation is tolerated. Collection requires no metadata schema migration or write during mark. Separately, idle metadata maintenance reclaims up to 256 free pages on databases already configured for incremental vacuum. Maintenance failures do not take down the App.

Permanent Thread deletion drops that Thread's durable roots. Its objects follow the same collection policy; surviving shared roots still retain their objects. The deletion record prevents reuse of a deleted Thread identity.

### Explicit Context Clearing

Clearing context replaces the selected root continuation with empty model history and fresh Agent Capability state. Only the UI-owned compact display history is carried forward; saved message positions and completed-response markers remain inspectable. Notes, embedded tasks, handoff/compaction state, explicit stored values, Goal state, and deferred requests do not carry forward. Unreferenced checkpoints follow the collection policy. Clearing context is not secure erasure.

The replacement retains the Thread identity, previous Run composition provenance, conversation excerpts, configuration, completion markers, Environment state, files, and attachments. External task-provider data and child Threads are not deleted or cancelled. Shared browser drafts are independent and unchanged. The next admission loads standing instructions and current configuration normally, without receiving the retained display history as model context. Context usage no longer falls back to an older observed request when native history is empty; accumulated usage is retained.

The App accepts this command only for a non-archived, inactive root with a selected continuation. The caller supplies the exact continuation ID reviewed for confirmation. Publication uses the existing immutable continuation envelope and compare-and-select boundary; stale selection or publication failure leaves the selected head unchanged. The mutation is serialized with process-local root admission, and successful clearing cancels any pending human-interaction timeout for the old continuation. No Run or model request is created. Other processes retain the ordinary compare-and-select concurrency contract, not distributed liveness guarantees.

### Goal Continuation State

The optional root [Goal policy](05-runtime-subagents-and-surfaces.md#goal-execution) is saved in the `a13n.harness-ui.goal` Capability namespace at version `1`. It retains the Goal identity, current objective revision, last delivered revision and optional diff baseline, additional-check counter, captured limit, status, pending restore audit and source, and observed input/output tokens. Legacy version `1` checkpoints load with revision `1`, no Goal ID, and no confirmed delivered revision. Missing state means no Goal; unsupported state versions fail explicitly. The namespace uses the existing complete checkpoint envelope and compare-and-select publication, without a new table or work queue.

The checkpoint is the authority for the objective. The Host atomically projects it to a `goal.md` in durable Thread files, addressed by Goal identity, revision, and content. A losing checkpoint edit cannot replace the selected revision's file. The model treats the projection as owner-managed and read-only, keeping progress in tasks and notes.

Native file references require the `view` tool and a readable `thread-files` mount; ACP uses a Host path when available. A reference accompanies short initial text and substitutes for long initial objectives in the model request. Checks point to the current revision, and restore audits explicitly ask the model to re-read it. Without a readable path, the Host provides the text inline.

Request-boundary checkpoints include current Goal progress after context-restoration notification. Terminal publication includes the final Goal outcome. Deferred response, eligible graceful-restart reconstruction, and admission inheriting a live Coordinator wait preserve this state. When graceful restart falls back to an interrupted model-request boundary, the Host carries a newer accepted objective into the handoff while preserving the boundary's delivery, audit, and usage state. Other ordinary prompt submissions remove Goal state; new Goal input starts a fresh policy. A new configured limit does not change a resumed Goal's captured limit.

The continuation read model includes the optional Goal projection. Current-process root-operation state takes precedence for live progress. Without a live operation, saved `waiting` progress projects as `waiting` only when the App still holds its exact selected continuation digest. The App establishes this process-local authority at successful settlement and retires it at admission, Goal cancellation, context clearing, archive, deletion, or shutdown. After process loss, saved `waiting` projects as `unverified_stop` without rewriting the checkpoint or replaying work. Other saved active progress projects as `suspended` when a deferred continuation is available and `unverified_stop` otherwise. Existing terminal outcomes remain inspectable after restart.

### Dynamic Child Source Compatibility

Thread configuration accepts `agent_source.kind="dynamic"` for Host-created children. Its ID identifies the retained child definition; the existing immutable child Run composition retains the complete role, Model and tool recipes. It is not a configured Agent resource. Resume uses the trusted Host-defined Harness path and the retained child composition rather than looking up a fabricated roster entry.

The forward migration replaces the `thread_configuration.agent_source_kind` CHECK constraint with a set that includes `dynamic`. SQLite copies that table without transforming its rows; existing identifiers, references and foreign keys remain intact. Migration runs against the ordinary exclusive startup boundary and verifies foreign keys. An interrupted transaction is rolled back and can be retried. The CHECK cannot be reverted while `dynamic` rows remain.

Stop every Harness UI process sharing the data root before upgrading. Upgrade TUI and WebUI together, then reopen the data root. Mixed-version access to the migrated data root is unsupported.

## Continuation Query Data

Root continuation selection commits a small, versioned read model in the same SQLite transaction as the selected head. It contains the deferred requests needed for decision display and the bounded latest retained activity. Both the continuation schema version and digest bind the projection to the selected immutable object. Failed compare-and-select leaves the old projection and head intact. Current-process activity is merged at query time, never persisted as liveness.

Activity and detail queries do not deserialize complete continuations. A missing projection or identity mismatch is unknown query coverage, not proof that no decision exists: detail does not offer run or respond until a matching projection is available. Execution admission independently verifies native continuation state. Current writers must provide the projection with continuation selection. Nullable columns support upgrading existing data and repairing missing or stale derived data, not a parallel legacy write API.

Background maintenance rebuilds missing projections in bounded keyset batches from verified immutable continuations, outside query paths and database transactions. Each repair compares the selected identity again before committing and does not change metadata, recency, completion, or execution state. Interrupted repair restarts from still-missing rows. Unreadable objects are diagnosed without publishing invented empty data or preventing other rows from being repaired. Repaired Threads emit scoped change notifications.

Verified configuration reads cache by exact immutable reference while checking the current SQLite head on every lookup. Returned configuration values are detached from cached mutable containers. Typed immutable-object decoding, publication serialization, display-history validation, and transcript projection run off the event loop.

### Display Reader and Legacy Materialization

The display reader admits a specific Thread and selected source (initial state, root continuation or latest child checkpoint). It returns the newest contiguous window, an earlier or later window using a cursor bound to the source and ordinal boundary, or a window around a turn or item. A normal native or materialized window reads only the manifest and intersecting pages, without reading unexpanded field content or taking an object publication lock. A read uses the immutable source admitted by its selection query; if object I/O fails after selection changed, it reports a history conflict.

Field hydration verifies the caller's Thread access, selected source, item and ordinal, exact field reference and public value purpose. The reader never exposes a parser or private compatibility object through field hydration. Guest presentation applies privacy rules to full decision inputs before exposing previews or references.

Opening a legacy root with a saved display prioritizes background materialization. The newest window, cursor pages, item jumps and field reads can use the verified legacy source while the sidecar is absent. The first read discovers absolute item coordinates across the linked prefix, including expanded multipart messages. Each window projects intersecting cuts with the same work anchors, turns, field identities and access rules as the materialized display. Cursors remain valid when the sidecar becomes available for the same source.

The App owns background migration independently of individual requests. Bounded process workers build immutable objects for distinct roots, prioritizing opened Threads and otherwise taking newest sources first. Apps share admission slots and check free disk before taking work. A per-source lock coordinates full materialization across Apps. Interrupted work can restart from a missing mapping and reuse verified objects.

The next durable checkpoint can adopt matching pages without copying native state or rewriting any legacy checkpoint. The first adoption verifies directory pages, sealed body pages and their field objects; a failed check revokes the sidecar and returns to the authoritative legacy display for the rebuild.

SQLite stores source-bound context headers and disposable sidecar mappings. The sidecar mapping commits only if the source is still selected; context accounting consults native metadata independently of transcript rebuilding and preserves completed materialization. Turn and item coordinates remain in the immutable display directory and pages. A mapping is a GC root only while its source and projection version match. A bad mapping can be revoked without invalidating the native checkpoint. Collection follows the display root through directory pages to body pages and field content, including direct tail and private parser references. A failed durable checkpoint edge still prevents collection; a failed disposable sidecar is revoked before a later mark.

Harness WebUI uses `GET /api/threads/{thread_id}/display` for the latest contiguous window, cursor pagination in either direction, and jumps to an input turn or an exact item and ordinal. `DisplayWindow` returns the selected continuation ID, completion version, stream position, canonical display items, intersecting turns, and earlier and later cursors. A cursor belongs to its Thread and exact source. The guest route uses the same contract and resolves admitted descendants through the shared root scope.

The default `window=raw` returns 64 ordinals unless `limit` selects 1–128. `window=conversation` accepts a tail read, an earlier/later cursor, a turn ID, or an exact item ID and ordinal. Select one target at a time; `limit` is exclusive with conversation mode. Conversation cursors prefer several turns of visible root prose or media, within the same limits for opening and pagination. Jumps admit the target first, then expand around it.

A conversation window omits live telemetry and `RUN_STARTED` / `RUN_FINISHED` observations. Failures, receipts and redactions remain in the projection. An exact jump to an admitted omitted observation returns a content-free placeholder. `covered_first` and `covered_last` report the inclusive raw ordinals accepted by the scan. Cursors and intersecting turns describe that range, even when no item was emitted. Earlier pages end before `covered_first`; later pages start after `covered_last`.

| Conversation access | Emitted items | Pages / raw items scanned | Projected JSON | Full privacy field reads |
| ------------------- | ------------- | ------------------------- | -------------- | ------------------------ |
| Owner               | 512           | 24 / 3,072                | 512 KiB        | —                        |
| Guest               | 256           | 8 / 1,024                 | 256 KiB        | 64                       |

The response budget includes items, refs, turns, cursors, and the envelope. A first emitted item can exceed the byte limit on its own to guarantee forward progress. While migration runs, conversation mode reads bounded legacy ranges in either direction using the same raw coordinates.

Conversation responses compact reasoning text and collapsed tool fields (`arguments`, `value`, `result`, `result_parts`, `applied_edit`) over 512 bytes into previews after access projection. Tool summaries retain stable paths, identifiers, and status fields; question and Inbox tools retain their inline presentation data. Visible root assistant text messages whose stored text was externalized inline their full text into conversation responses when the text fits the window byte budget (and guest field-read budget); replies larger than the window budget retain their `ContentRef` for on-demand hydration, and an inlinable reply that would push a non-empty window over budget starts the adjacent cursor page instead. This wire projection leaves the selected checkpoint unchanged. Existing public refs retain their identity; newly omitted inline values receive deterministic field refs.

The content endpoint addresses an omitted field by Thread, selected source, item ID, ordinal, field, and public reference ID. It returns a public stored value or the full, already-authorized inline value only if the request matches the ref generated by the same projection. Hidden fields are unavailable, and a changed source requires a fresh display read. Guest visibility and tool privacy use full policy inputs before previews and references are returned.

A direct input is an ordinary turn without a schedule origin or a cross-thread message marker (`harness_ui.thread_message` or the hidden `a13n-harness-ui.thread-message-context` source on any input part). `GET /api/threads/{thread_id}/input-history` returns direct inputs newest first, with 12 entries by default and a `limit` of 1–100. Each entry contains the turn ID and input and output previews. An unambiguous indexed composer source ID links an accepted Send to its canonical turn; it is already visible on the direct input’s transcript parts. The shared route uses the same response under the grant’s Thread scope. The query seeks backward from the tail of the existing display directory, independently of the conversation window, and skips indexed ranges with no direct inputs. It uses no additional persisted index.

The response identifies the selected continuation and the Thread’s `history_revision`. A cursor points to the next older eligible position and binds to the Thread and history revision. An append-only checkpoint preserves older cursors; replacing conversation history advances the revision in the same transaction and rejects earlier cursors. The optional expected continuation still selects the exact source for a read. Clients paging older results across ordinary checkpoints use the cursor without requiring the original continuation.

The compatibility endpoints retain their behavior: `/display/inputs` and the shared `/inputs?navigation_only=true` return direct inputs oldest first. By default `/inputs` returns all turns. These cursors bind to the Thread, exact continuation, and directory mode.

New turn overlays record `thread_message` explicitly, so a complete directory serves previews without opening message pages or omitted fields. Older overlays can omit the flag. The directory resolves those inputs from their pages and any externalized metadata, reconstructing only spans missing turn overlays. A jump to a reconstructed turn ID resolves the same turn from the selected original display and includes the input and its overlay in the target conversation window. Display windows reuse the input items already read and leave unavailable classifications unknown. These reads preserve the original seals.

Protocol compatibility readers retain absolute transcript and saved-output row/part coordinates. Root readers resolve those coordinates and tool, title, and App links against the selected display directory; the child compatibility transcript retains native message coordinates. Sparse `conversation_json` is accepted when decoding older manifests but is no longer used for display. SQLite retains narrow source-bound headers and sidecar mappings; the rebuildable compressed transcript tables are removed without changing authoritative display or native state objects.

Usage summaries read narrow contributions from one SQLite snapshot. A latest-request query decodes only the selected compressed record. First-observed ordering remains stable across scope updates and determines capped currency attribution. Status reports an approximate object count: this App tracks its own publications and removals, with startup and hourly reconciliation for shared access. Status requests do not enumerate the object store.

### Working-State Query Projection

Root work queries use an independent, versioned SQLite projection bound to the exact selected initial-state or continuation kind, schema version, and digest. It retains complete task status counts, one active task, note availability and total count, and separately stored bounded task and note pages. Summary queries do not fetch detail columns. Neither display history nor complete Capability state is retained in this projection, and Thread list/detail read models do not carry private work values.

Current writers publish work from their already available state after Thread creation, successful root checkpoint selection, and context clearing. Publication atomically replaces all work sections only while its source remains selected, without changing Thread metadata, recency, completion, or execution state. A failed derived publication cannot undo or misreport a selected continuation; missing or stale projections remain unavailable until repaired. Live owner observations retain precedence, and provider-observed task data is never persisted as an embedded task snapshot.

Background maintenance rebuilds missing, stale, or obsolete work projections in keyset batches from verified selected immutable objects, outside database transactions and query paths. Initial states are supported as well as continuations. A source already loaded for continuation query repair is reused for work repair rather than loaded again in the same pass. Each publication rechecks source selection; unreadable objects remain unavailable, are diagnosed without payload content, and do not prevent other rows from being repaired. Successful repairs emit scoped work invalidations. No task or note query falls back to loading complete history, including after restart or upgrade.

The additive migration creates an empty derived table without scanning or rewriting saved objects. The primary key supports per-Thread lookup and cascading cleanup. Existing state files and selected heads remain unchanged. Interrupted publication retains either the previous complete projection or its complete replacement; interrupted repair retries still-missing sources. Older writers can leave this projection missing or stale when advancing a head; identity binding rejects stale data until forward repair.

## Saved Root Completions

Each root Thread retains its latest qualifying successful completion independently of current-process receipts, excerpts, and navigation recency. The relational marker contains a monotonically increasing completion version, Run ID, selected continuation identity, and completion time. A missing marker means version zero. Successful terminal continuation selection for a qualifying Run updates this marker in the same compare-and-select transaction; a failed selection cannot publish a completion. Repeated publication for the same Run does not advance its version. [Quiet completion](05-runtime-subagents-and-surfaces.md#quiet-completion) without visible assistant text leaves the existing marker unchanged; Bot retains its visible-result rule. Unexpected exceptions and cancellation remain non-successful even when a completed model outcome is available. Environment cleanup diagnostics retain their existing root outcome semantics.

Request-boundary checkpoints, subsequent running work, failures, suspension, cancellation, metadata edits, and navigation never clear or advance a prior successful marker. The marker describes saved success, not a durable receipt or execution liveness. Shared reading state is stored on the same Thread row as `unread` and an independent monotonic `read_state_version`. Each new independent root or Coordinator completion sets unread and advances this revision in the same transaction; Coordinator workers still retain saved completion markers without participating in shared unread state, and idempotent publication for the same Run does neither. Reading and manual unread commands overwrite this fixed-size head without changing completion facts, metadata versions or recency. Exact completion/revision fencing and browser visibility conditions follow [Shared unread conversations](webui/04-workbench-interaction.md#shared-unread-conversations). Transcript projection carries the completion version from the same detached Thread snapshot used to choose its history; reading a newer marker independently cannot acknowledge older rendered history.

The additive SQLite upgrade initializes existing Threads at version zero without inspecting or guessing historical outcomes. A later forward-only cleanup migration clears any historical `unread` flags on `coordinator_worker` rows (advancing their `read_state_version` once) without altering completion markers, timestamps, or non-worker unread state. Supported older writers can omit the new columns and preserve existing markers, but cannot publish new completion evidence. Browser-close and server-restart recovery applies to successes recorded by a writer supporting this marker; it does not replay interrupted execution.

## Navigation Recency

A Thread has an independent nullable `touched_at` navigation time. New Threads initialize it to creation time. Explicit touch advances it monotonically in one short transaction without changing `updated_at`, conversation activity, metadata/configuration versions, excerpts, or continuation selection. It is navigation metadata, not evidence that input or work has been saved. Ending a root operation advances navigation recency before terminal status is published, including completion, failure, cancellation, and suspension. This final touch is best effort: a storage failure is logged without replacing the operation outcome. Reads, checkpoint saves, progress, and metadata/configuration edits never touch navigation recency.

Explicit surface prompt/deferred-response admissions and explicit cross-Thread create/run operations touch before dispatch, after rejecting conflicting active admission. A touch failure prevents that admission. Accepted human steering touches after enqueue; a touch failure is diagnosed without reporting the already-enqueued input as rejected. Background cross-Thread messages and Agent steering do not touch the target. Opening a conversation alone does not touch it. The App and authenticated HTTP touch operation allow a caller to explicitly advance root navigation without starting work or restoring an archived Thread.

Navigation sorting uses `coalesce(touched_at, created_at)`, descending with the Thread-ID tie-breaker. The additive SQLite migration seeds existing rows from their prior `updated_at` once, preserving the initial order without reading historical objects. Nullable storage allows supported older writers to omit the new column; such newly created rows fall back to creation time. Older writers continue to update existing fields without changing a previously touched navigation time. Upgrade performs one metadata scan and creates the navigation index under the existing serialized migration transaction.

## Saved Conversation Excerpts

A Thread retains bounded deterministic display excerpts alongside its selected continuation: the first authored input (512 characters), latest authored input (2048 characters), latest corresponding assistant text (2048 characters), and reply kind (`none`, `progress`, or `final`). These are literal whitespace-normalized excerpts with explicit truncation, not model-generated summaries. An explicit Thread title remains independently editable and is never overwritten by automatic extraction. Attachment-only input uses original names or media types, never binary payloads or internal attachment paths.

Request-boundary checkpoints derive excerpts from their canonical saved history while preserving the established first input. Terminal saving also uses excerpts collected from the root's native input, delivered steering, and closed assistant text before best-effort surface delivery. Hidden context overlays, system prompts, tools, thinking, descendant events, and background-process or subagent notifications do not become authored input. Each new authored input clears the preceding reply; a reply is final only when the root completes with that output. A suspended, failed, or cancelled checkpoint can retain progress or no reply. Excerpts survive model-history compaction without being reconstructed from a compact summary.

The complete continuation bundle carries its excerpt. Selecting that continuation updates the relational excerpts and their Unicode-casefolded search text in the same short compare-and-select transaction. Selection conflicts and publication failures retain the previous excerpts. Display data never reconstructs execution state, proves live work, or promises durable root-input acceptance. Hard process loss without a selected checkpoint retains the prior saved preview.

Conversation activity time changes only when new authored input or assistant text is saved. Metadata/configuration edits retain that time; empty Threads use creation time for activity sorting. Search text contains Thread ID, explicit title, and the saved excerpts. Title changes update search text with their metadata transaction, without changing the saved conversation. Session queries use these relational values and never hydrate continuation objects to build a list.

The additive local schema upgrade preserves existing Thread/checkpoint data and seeds name/ID search in bounded metadata batches. It does not scan historical object files during startup. Existing checkpoints without excerpts remain readable; new executions populate excerpts from observed conversation. The migration needs the ordinary local SQLite migration write transaction and one metadata scan plus activity-index creation. An interrupted transaction is retried through the existing migrator.

## MCP Resource Index Compatibility

Resource index identity is `(generation_digest, resource_kind, resource_id)`, not a physical source path. Multiple MCP resources can point to one source without duplicating source rows. The SQLite upgrade rebuilds only the derived resource index table, preserving existing rows and leaving Thread and continuation data unchanged. The rebuild takes a write lock and scans the local index; no external I/O or background backfill is required. Startup migrations retain their existing serialized transaction and rerun behavior. Older binaries do not support the new schema; use forward repair rather than mixed-version access.

## Child Threads and Execution Segments

A logical async child is an ordinary Thread with a `parent_thread_id`. `delegate` creates the child and segment zero. `resume_subagent` keeps `thread_id`, applies an optional sticky configuration patch, creates a new `child_run_id`, increments `segment_index`, and starts from the selected child `HarnessState`.

```python
class ChildExecutionHead(BaseModel):
    execution_id: str
    parent_thread_id: str
    child_thread_id: str
    child_run_id: str
    segment_index: int
    run_composition: ObjectRef
    status: Literal["running", "succeeded", "failed", "cancelled", "lost"]
    selected_checkpoint: ObjectRef | None
    resumed_from: str | None
    failure: SafeFailure | None
```

The composition identifies the Agent definition used by that segment. It is historical provenance, not a permanent child-definition compatibility gate. A later child segment can use a different Agent, Capability, Plugin, MCP, Project, or Environment profile selection while continuing the same child Harness history.

A saved `running` status means only that no terminal checkpoint or explicit local loss was selected. It is not evidence that a process, task, or connection remains alive. A surface view therefore reports persisted status separately from current-process activity and available actions. Another App can inspect saved projections but cannot steer, cancel, wait on, or take over a vanished local execution.

### Child Checkpoint

A child checkpoint contains the exact execution correlation, Run composition reference, `HarnessState`, display root reference, compact compatibility display, terminal fact, and creation time. Before each model request, the Host saves and compare-and-selects a nonterminal checkpoint using the same request-boundary capability as root execution. This costs one full-state write per model request per running child. A successful selection advances the expected pointer and removes the superseded checkpoint from the same Run; failed compare-and-select preserves the newer writer's selection. Checkpoint reads and removal coordinate under the local checkpoint lock for the Thread. Database sessions end before object I/O or model execution.

Progress selection does not change execution status or resumability. Only `succeeded` executions with eligible terminal checkpoints are resumable; stopped, failed, cancelled, lost, and running children remain ineligible. An unplanned exit can leave a selected progress checkpoint and a saved `running` head that is locally unavailable. Existing explicit loss recording can mark the execution `lost`; neither case removes readable progress or creates takeover authority. Startup does not infer new loss facts.

Terminal publication follows:

1. finish the child Run and Environment cleanup;
2. construct and validate the complete terminal checkpoint;
3. publish the immutable checkpoint;
4. select the checkpoint and terminal execution status in one short transaction;
5. acknowledge terminal completion.

An execution is not `succeeded` until step 4 commits. A checkpoint failure never promotes an earlier progress checkpoint to terminal success. If the terminal transaction exhausts SQLite’s writer wait, the live child segment ends and the saved head remains unchanged. An unowned active head is observed as `unknown`; terminal result delivery requires a committed terminal head.

### Subagent Detail Retention

`process.subagent_detail_retention_days` in `config.yaml` accepts a positive integer and defaults to 7 UTC days. `"never"` disables expiry. The setting is applied at App startup. Bounded storage maintenance considers a segment once its terminal settlement and last execution update are both older than the retention period. Active or settling executions, active descendants, busy parent Roots, deferred decisions, pending tool or completion delivery, and planned restart handoffs protect the needed checkpoints.

The App verifies the selected checkpoint against its execution and prepares an outcome receipt before removing resumable detail. The receipt retains the execution, child Run, parent and root Thread identities, terminal status and any safe failure, the complete saved final answer if one exists, and retained MCP App references. Large answers use the same immutable display content and authorized `ContentRef` reads as ordinary display. An existing final-answer output target still resolves; removed activity positions and full transcript cursors do not. The receipt has a distinct display source.

A short compare-and-select transaction checks the exact head, successor state, and eligibility again, then publishes the receipt and clears the checkpoint reference together. The child Thread, execution rows, `resumed_from` links, and root-family usage accounting remain until permanent root deletion. Ordinary checkpoint collection reclaims the unreferenced checkpoint and unshared display objects after its grace period; the outcome display remains a collection root.

### Compact Child Display

The display includes bounded closed assistant text, non-encrypted thinking, completed Tool summaries, failure, and completion metadata. It excludes open content, running Tool calls, encrypted reasoning, unrelated custom events, and duplicate terminal output. It is inspection authority only and cannot reconstruct `HarnessState`. Optional child attribution and ordered AG-UI 1.0 tool content parts survive saved display and surface projection within the same bounds. Missing historical child display remains unavailable: model history is not a substitute for retained display. These additive display fields neither reset continuation storage nor erase usage ledgers.

## Environment State

Current Environment state is selected independently from continuation. Its complete private key contains:

```text
Thread ID
+ Environment profile identity and normalized profile digest
+ Host adapter key
+ normalized Project root path
```

The profile digest reuses the accepted generation's canonical normalized content for Provider and Host-adapter behavior and excludes source formatting and display-only fields. Switching Project, Provider, or behavior configuration cannot retarget another state entry. Removing a root or changing the selected Environment profile leaves its prior state dormant; selecting the same compatible profile identity, behavior, and root later can reuse it. Changed state uses expected-reference selection and never silently overwrites a concurrent newer value.

## Retained Tool Executions

Retained execution identity, result availability, cancellation request and delivery acknowledgement survive App restart. Immutable payloads retain native results, retry outcomes and spill content under the originating Thread and execution. A result expires at the earlier of one day after completion and one hour after its first acknowledged consumption. Repeated reads do not renew retention. Terminal metadata remains for one further day after result expiry to reject late publication, then bounded maintenance removes it. Collected executions cannot be recreated by late saves; active executions do not expire.

The local checkpoint lock serializes payload reads, publication, and garbage collection on the App's event loop. Indexed expiry releases the selected digest in SQLite before removing its file. The orphan sweep considers only files unselected by SQLite and older than ten minutes, rechecking both before removal. Each payload publication has a fresh identity, so a retry cannot select an older orphan's digest. The grace window covers the ordinary interval from file publication to head selection across Apps; a process stalled across the window can race with orphan removal.

Recoverable native Shells retain their original resolved composition, mount and start correlation before dispatch, followed by exact Device generation, Session and process identity. Recovery reconstructs only the captured Environment route and fresh credentials needed to supervise that process. Current desired configuration does not retarget the old invocation. A missing native resource becomes `lost`; transient unavailability remains retryable. Recovery never runs the original command again. App-owned daemon shutdown may destroy the native state and therefore cannot promise process survival; an independently running daemon can retain it.

Local OS locks exclude competing Apps from the same execution and Session binding. Multiple borrowers in one App share a matching Session. Releasing the last borrower detaches its connection; a successor takes over using the durable descriptor and Envd owner epoch. Binding changes use independent contexts. Locks end with their owning process; saved records alone grant no live control authority.

Pending completion hints survive restart until result expiry; expired hints no longer trigger delivery and are collected with the retained execution. Delivery ownership remains held through settlement. Active execution admission rejects input once cancellation is requested. Idle automatic continuation requires the latest root execution to be `completed`, or the latest child execution to be `succeeded` with a resumable checkpoint and unchanged configuration/generation authority. Cancelled, failed, suspended or unknown executions await explicit input; saved active status after process loss does not authorize automatic execution. New explicitly admitted input can use retained results from earlier executions. Native recovery, result retention and automatic conversation continuation are separate boundaries.

The retained Tool Execution payload also stores SEP-2663 task handles. On App restart the existing execution owner recovers polling under the original Thread and saved MCP connection recipe. It does not run the original tool again.

External executions share the retained execution table and immutable payload store. Admission is atomic create-if-absent and allows at most eight open external executions per Thread. The first response or dismissal atomically publishes one terminal state; an exact authorized response retry observes that state. Open rows have no process owner or interaction expiry and survive shutdown and orphan recovery. Clear context and rewind cancel open rows and supersede undelivered or uncertain hints in the same continuation-selection fence. Fork creates no external rows. Archived Threads reject response settlement.

## Recovery

Startup validates retained values lazily and reloads the file configuration together with current Content Plugin directories. It recovers eligible native Shell supervision and pending completion hints from their durable records. A single-use [restart handoff](#graceful-restart-handoff) separately permits continuation from an exact safe checkpoint. Root receipts, unsaved input and Python call stacks remain process-local; display and execution summaries do not grant replay authority.

An ordinary Thread admission resumes from its selected continuation using its current sticky configuration unless the next admission applies a patch. A Thread with no selected continuation starts its first Run from the immutable empty `HarnessState` created with `HarnessState.new()` when the Thread was inserted. The generated Harness `thread_id` is the Harness UI Thread ID. If selected resources are missing from the current accepted generation or cannot reconstruct against installed dependencies, the Run fails before dispatch; recovery does not fall back to the composition that produced the prior continuation.

| Last stored fact                      | Recovery behavior                                                               |
| ------------------------------------- | ------------------------------------------------------------------------------- |
| No new continuation selected          | Resume the prior selected continuation                                          |
| Continuation object published only    | Resume the prior selected continuation                                          |
| Child nonterminal checkpoint selected | Retain for inspection; do not infer liveness, replay, or permit linked resume   |
| Child terminal checkpoint selected    | Serve the saved terminal view and permit policy-authorized linked resume        |
| Selected object missing or invalid    | Fail read or resume explicitly                                                  |
| Current Thread resource missing       | Preserve Thread and checkpoint; reject the next Run until configuration changes |

External model, tool, and Environment effects can be unknown and may repeat after explicit retry or linked resume.

## Graceful Restart Handoff

A normal WebUI shutdown saves eligible work for a sequential restart. The [App lifecycle](05-runtime-subagents-and-surfaces.md#graceful-webui-restart) owns cooperative draining and finalization; the server owns signals and connections. No preparation API or UI action is required. An external operator or process supervisor owns stopping, installing, and starting the application. Only one execution-owning App participates at a time; overlapping or mixed-version execution owners are not supported for this workflow.

One local handoff record references existing immutable compositions and checkpoints. It contains a generated batch identity, lifecycle state, task references, safe diagnostics, and restoration results. Each task reference identifies the original Thread and Run, recovery cause (`graceful` or `process_loss`), root lineage, exact checkpoint and composition; a child also retains its execution, parent scope/composition, execution identities, and usage limits needed for reconstruction. Older handoffs without a cause read as `graceful`. The record does not duplicate conversation history, store credentials, or become a root-input queue.

```mermaid
stateDiagram-v2
    [*] --> watching: Select a root model-request checkpoint
    watching --> watching: Arm next request or withdraw before effects
    watching --> ready: Normal shutdown finalizes eligible families
    watching --> consumed: Claim safe candidates after process loss
    ready --> consumed: Claim finalized shutdown handoff
    consumed --> consumed: Save restoration results before model release
    consumed --> watching: Newly staged roots arm their own boundaries
    consumed --> ready: A later graceful shutdown saves new work
```

Pausing is an in-memory observation, not a durable `ready` fact. Normal shutdown saves each paused root continuation and each paused child checkpoint, completes Environment cleanup and state publication, then publishes `ready` for complete root families. A drain timeout may reuse a root's still-armed model-request checkpoint after joining that model Run. A task with unfinished tools, failed cleanup/state publication, or a missing checkpoint blocks its own root family while unrelated finalized families remain eligible. Tasks which completed, suspended for a human decision, or were explicitly cancelled are excluded. The handoff uses the existing local table and preserves Thread and object identities. A paused ACP root's checkpoint holds its session identity, partial transcript and usage, and any active Goal progress. A prompt held before dispatch is saved inside that checkpoint for the same session. In-flight ACP prompts are never `watching` candidates.

During ordinary owner-WebUI execution, `watching` contains only root model requests whose exact checkpoint has been selected durably. The Host withdraws a candidate before response processing, tools, output handling, or acknowledged Stop. A later model boundary may arm a new candidate after completed tool results are saved. An active asynchronous child does not block an otherwise safe root checkpoint: completed delegation results retain their execution IDs, and process-loss recovery restarts only the root. Children retain their saved heads without automatic resumption or an invented terminal status; native inspection reports unavailable ownership through its existing failure observation. Child continuation requires graceful family finalization. Live, Bot and Memory execution retain their separate lifecycle policies.

After force kill or process loss, an armed candidate permits a fresh model request from its exact checkpoint. Recovery requires that the selected checkpoint and producing composition still match and that the original saved execution is still `running` with the same Run ID. Archive, explicit cancellation, a pending human decision, changed selection, and incompatible reconstruction block admission. An empty `watching` record is not claimable. Neither saved active summaries nor an arbitrary older checkpoint authorize recovery.

The next execution-owning WebUI startup atomically changes a nonempty `watching` or `ready` record to `consumed` before reconstructing work. Nonowner Apps neither claim nor overwrite candidates. A second opener cannot consume the same batch. An interrupted staging attempt never automatically retries its consumed authority, even if no model request was sent. After successful staging, root-only work arms newly selected boundaries before model release, so a later process loss can recover those new Runs. Consumption results remain diagnostic history rather than a global admission lock; no administrative reset is required. Sequential replacements must use compatible payload readers; older releases that cannot decode `watching` are not rollback readers for that handoff.

Recovery reconstructs collaborators from the captured compositions and exact saved checkpoints, with current credentials and compatible installed implementations. It does not substitute the latest Thread selection or synthesize user input. External ACP roots use the [ACP session staging and hidden continuation](05-runtime-subagents-and-surfaces.md#graceful-webui-restart) contract. Root tasks receive new process-local receipts and Run IDs on their original Threads. Child tasks receive new linked execution segments on their original child Threads; their old cancelled segment records a graceful-restart reason and identifies its successor. This internal exception requires the matching consumed handoff, exact checkpoint/composition, and no existing successor; it cannot enable ordinary resume of cancelled or lost children.

The selected task forest is staged at its first native model boundary or at the reopened ACP session before any restored model request or ACP prompt is released and before App startup completes. A process-loss batch contains root tasks only; its historical child segments are not added to staging. A finite budget covers both reconstruction and reaching those boundaries. Descendants can reconstruct a historical parent scope without rerunning a completed parent. Parents receive only their own child-successor mapping and can inspect/control those successor IDs. Failure to reconstruct or reach the startup boundary cancels that root family's staged work while leaving other successfully staged families eligible. Restoration results, including safe failure reasons and successor correlations, are persisted before model release. They remain saved after another restart; `consumed` does not mean the continued tasks completed successfully.

A pending human request remains at its saved deferred continuation without an invented answer or restarted timeout. Saved steering remains part of the Harness checkpoint; a new message or answer rejected during shutdown has no durable acceptance. Browser drafts, live streams, native terminals, and Run-local shell references are outside the handoff. Model requests may be issued again from an armed checkpoint. Unknown tool and Environment effects remain subject to explicit inspection and retry; the handoff does not provide exactly-once external effects.

## Private Failure Diagnostics

Recognized model failures and unexpected execution errors produce a best-effort private JSON report in the operating-system temporary directory. The report contains component versions, Python/platform metadata, Thread/Run correlation, exception chains, and frame locations, but no frame locals, source lines, configuration snapshot, transcript, or serialized checkpoint. Exception messages can themselves contain sensitive provider content; the report is user-reviewed diagnostic material, not a safe public payload. Files use owner-only access where supported. A report-write failure never replaces the execution error or blocks checkpoint publication.

The terminal failure presentation identifies the report path and the repository's new-Issue entry point, requests reproduction steps, and tells the user to review sensitive content before sharing. Nothing is uploaded automatically. Normal diagnostic logs retain safe exception types and stack locations with Thread/Run correlation, not raw exception messages or provider bodies. Reports and logs never reconstruct or select continuation state.

## Failure Semantics

| Failure                                         | Outcome                                                             |
| ----------------------------------------------- | ------------------------------------------------------------------- |
| Immutable serialization or publication fails    | No selected reference changes                                       |
| SQLite selection fails after object publication | Prior selected head remains current; object is unreferenced         |
| Thread configuration version conflicts          | Stale patch is rejected without partial selection changes           |
| Root process exits abruptly without cleanup     | Prior continuation remains current                                  |
| Child process exits abruptly during a segment   | Saved nonterminal head remains; no liveness or takeover is inferred |
| Child terminal checkpoint cannot be selected    | Execution is not reported as succeeded                              |
| Live delivery fails                             | Saved heads are unaffected                                          |

## Invariants

01. Files own desired resources; SQLite owns accepted projections and mutable runtime heads.
02. Thread configuration is sticky, exact, versioned, and replaceable between Runs.
03. Thread metadata and Thread configuration are independent versioned heads.
04. Every admitted Run has one immutable resolved composition.
05. A continuation records but is not permanently bound to its producing composition.
06. Root receipts, input, and active Runs are not durable work records.
07. Deferred response authority is the exact selected suspended continuation.
08. Compact display never becomes Harness continuation state.
09. Automatic continuation requires a single-use safe-boundary handoff: an armed root model request or a finalized graceful root family. Python call stacks and uncertain tool effects are never automatically replayed. Retained native Shell recovery acquires local ownership and reconnects the exact Provider process; completion hints require current execution eligibility.
10. Transactions remain short and outside file or external execution I/O.

## Thread Object Library

The optional Harness [Object Store](../a13n-harness/24-object-store.md) binds a private library to the current root or child Thread. Immutable bytes and an atomic metadata catalog live under `data_root/object-library/<thread-id>`, independently of disposable Thread scratch, submitted attachments and continuation objects. Fresh Runs and App restarts reopen the same library; copying history into another Thread does not copy library authority.

The Host serializes catalog mutations, promotion, read refresh and LRU eviction with a per-library OS lock. It publishes catalog removal before deleting bytes; unreferenced interrupted files are reclaimable on later access or maintenance. Reads verify size and digest. A completed read returns detached bytes.

`process.object_store` supplies `temporary_ttl_seconds` (default 86400), `max_temporary_objects` (32) and `max_temporary_bytes` (67108864), each positive. Actual reads refresh idle TTL and LRU order; metadata inspection does not. Explicitly stored entries survive temporary expiry and eviction until deletion. Startup and hourly storage maintenance also expire inactive Thread libraries and clear bytes whose Thread has been deleted. Thread deletion clears both retention tiers; maintenance repairs interrupted cleanup. Policy changes apply on App restart. Agent selection of `object_store` is captured for the next Run through ordinary Capability composition.

MCP resources accept the shared [Object Reference Transport](../a13n-harness/24-object-store.md#object-reference-transport) `object_ref_tools` rules by original server tool name, with an empty map by default. `"*"` sets a server-wide default; exact names and patterns such as `"*_upload"` select individual tools or groups. The resolved Run recipe captures this map. Harness owns matching, capture and target hooks; the UI Host supplies only storage and trusted target selection.
