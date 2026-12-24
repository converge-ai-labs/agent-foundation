# Runs: input, execution and history

## Design position

A thread's history advances only through runs. Four operations move it: **accept** turns queued input into a run, **claim** gives a worker a leased attempt of that run, **execute** drives the Harness and commits checkpoints, and **seal** records the outcome. PostgreSQL owns input assignment, execution authority and the pointer to each run's committed checkpoint; object bytes, Redis frames and worker memory never decide any of them.

Accepting an input does not prove the agent saw it. The Service guarantees at-most-once incorporation of each entry into its assigned run's committed continuation. It does not guarantee exactly-once model requests, tool effects or sandbox changes.

At execution, accepted input distinguishes message content from a deferred-result batch correlated to the exact waiting run it answers. The Service owns both until committed history incorporates them. A resumed run retains its accepted answers in `resume` and the original requests in its waiting parent's checkpoint. Restoring an own checkpoint does not discard that input: the worker supplies remaining results in recovery mode, without replaying old approval grants or duplicating recorded results. Pre-effect checkpoints remain required; recovery uses their continuation plus unincorporated accepted input rather than a second Harness-owned result store.

## Boundaries

| Concern                                                                                          | Owner                             |
| ------------------------------------------------------------------------------------------------ | --------------------------------- |
| Verbs, execution authority and principal validity                                                | [03](03-tenancy.md#authorization) |
| Agents, revisions, per-run overrides and caller headers                                          | [04](04-resources.md)             |
| Environments, thread mounts and what an attempt mounts                                           | [06](06-environments.md)          |
| Memories, thread memory mounts and what an attempt executes with                                 | [11](11-memory.md)                |
| Run objects, display, the session stream, usage records, outbox and lifecycle webhooks           | [07](07-facts-and-delivery.md)    |
| Worker wakeups, sweeps, admission policy and settings                                            | [09](09-runtime.md)               |
| Routes, preconditions and `Idempotency-Key` replay                                               | [10](10-api.md)                   |
| Input capacity, source selection, resume, assignment, the checkpoint commit, seal and child runs | This chapter                      |

## Model

- A **session** groups related threads. Its `last_run_id` names the most recently accepted run of any of its threads.
- A **thread** advances one history at a time. It has an inbox, desired environment and memory mounts ([06](06-environments.md#mounts), [11](11-memory.md#mounts)) and caller headers ([04](04-resources.md#caller-headers)).
- An **entry** is one queued input: a `message`, `child_result`, `child_message`, `tool_result`, `browser_handback` or `desktop_handback`. Only a pending `message` can be edited.
- A **run** starts from one source: an inbox entry, the answers that resume a waiting run, or redemption of a realtime session ticket. It freezes an agent revision, options and an execution identity, and may incorporate further compatible entries. Its initial history never changes.
- An **attempt** executes a run under a renewable lease. Ordinary run recovery and handoff replace the attempt while preserving the run and its assigned inputs. A realtime run has at most one attempt.
- A **checkpoint** is resumable Harness state, committed by moving the run's pointer to an immutable object. The display committed with it is what viewers see ([07](07-facts-and-delivery.md#checkpoints-and-display)). A checkpoint never rolls back external effects.

[Schedules](13-schedules.md#objects-and-ownership) select a mutable Session/Thread target, create new Threads or queue messages in a fixed Thread. Their trigger Entry and waiting/resume Run associations are owned by that contract; ordinary input and Run lifecycles remain unchanged.

[Browsers](14-browsers.md#resource-and-binding) owns the Thread's desired Browser bindings and their frozen Run catalog. Its [handback input contract](14-browsers.md#handback-input-and-durable-observation) uses this chapter's existing assignment, capacity and continuation mechanisms, with revocation checked before durable incorporation and any derived model summary.

## App activation

Every newly accepted Run freezes organization App policy and installed factory ownership in its immutable `app_activation` JSONB column. This field is separate from caller-authored options and Harness continuation. Same-Run recovery retains it; a new durable child, resume or result/handback successor captures current policy. [15: App plugins](15-app-plugins.md#accepted-run-activation) owns the snapshot schema, inventory checks, inline availability ceiling and disabled deferred-target semantics.

## Session display identity

A Session optionally carries a caller-owned `title` and structured `origin`, independent of Thread execution lineage. Applications set these values in `POST /sessions` or in the optional `session` object of `POST /threads`, alongside Session labels, memory settings and the [primary environment recreation policy](06-environments.md#confirmed-loss-of-the-primary-environment). `session` and `session_id` are mutually exclusive; inline creation and the first input commit atomically under the existing idempotency key. Omitting `session` preserves the previous request digest and creation behavior.

`title` is trimmed, nonempty when supplied, and at most 256 characters. If the Session has no title when its first input is accepted, Service stores the first input's text with whitespace collapsed and a 256-character limit. Later inputs do not replace that title. Existing Sessions are not backfilled from historical input.

`origin` contains a required application key `application` (up to 128 characters), optional readable `name` (256) and application-owned `external_id` (512). These fields name the application and conversation a Session came from; they carry no link to the external system, grant no authority, do not establish verified provenance, and are not inserted into model context. Project, role and other application dimensions use existing Session labels.

`PATCH /sessions/{session}` uses the Session's existing `run` permission and `If-Match` precondition. Omitted identity fields remain unchanged; explicit null clears them. A supplied origin replaces the entire object. Creation, read, list and update representations expose both fields, including null for older Sessions. These representations also expose `auto_recreate_lost_environment`. A patch can set the boolean and omission preserves its value.

## Execution queries

Read-only JSON queries expose Session and Thread lists/details, inbox lists/entries, Thread Runs, Run details, a Run's agent, display items and saved content, lineage, Attempt lists/details, traces and Findings through the HTTP API and explicitly admitted MCP operations. The client-only realtime availability query checks whether the caller can open a voice connection for its current selection. Live output streams, fork and resume remain outside internal platform admission. The separate opt-in `execution_control` group admits the commands described below. Thread detail includes desired `environment_mounts` and their Thread version from one database statement; lists, submission receipts and stream Thread views retain their smaller shape. Run detail continues to expose that Run's accepted mounts.

`GET /runs` searches within the selected workspace independently of Session IDs. Optional `agent_id`, `session_id`, `thread_id`, `principal_id` and `status` filters combine with timezone-aware `created_after` (inclusive) and `created_before` (exclusive) bounds on Run creation time. Results use newest-first `(created_at, id)` keyset pagination; cursors are bound to workspace and filters. Time bounds must be ordered. This finds historical failures, unlike Session filters based on each Session's latest Run.

`GET /runs/{run}/attempts/{attempt}` returns one Attempt only when it belongs to that authorized Run. The result includes its lifecycle, replacement, build and trace correlation fields, never worker lease credentials. An Attempt failure and a final Run failure are distinct; missing or expired trace evidence does not establish execution success.

### Text search

`GET /sessions`, `GET /threads` and `GET /runs` accept optional `text_query` (at most 1024 characters and 64 distinct query terms). All terms must match within one Run; Session and Thread queries select those with at least one matching Run in the authorized workspace. Existing filters, time ordering and pagination remain in force, and cursors include `text_query`. A canonical Session/Thread ID in Session `q` selects only its exact owner. Other `q` values match literal case-insensitive substrings in title, origin fields and label values, OR the same retained Run text search. The optional `application` filter matches `origin.application` exactly; it combines with labels and other filters using AND. Metadata substring matching treats `%` and `_` literally. Empty or punctuation-only `text_query` matches nothing. There is no relevance ranking, phrase search, highlighting, fuzzy matching or arbitrary substring guarantee.

`GET /sessions` and `GET /threads` retain their detailed default and accept `view=compact` for bounded identity discovery. Session summaries contain ID, workspace, title, creation and update times; Thread summaries contain ID, workspace, Session ID and creation time. Compact queries select only these columns and omit execution configuration, message history, previews, Run counts and costs. Session compact views require the default `updated_at` sort; metric sorts remain available through detailed views. Both views retain workspace authorization and cursor pagination; compact responses also obey the shared response budget.

Session `title` is a literal case-insensitive substring filter, independent of broad `q` search. Thread `q` resolves an exact ID across the workspace, or matches an ID prefix when `session_id` is supplied. `event_target=true` filters before pagination: Sessions must be ordinary conversations without an App owner; Threads must be ordinary conversations, unarchived, without a fixed Agent snapshot or managed analysis. These are discovery filters, not authorization to execute: saving a subscription and accepting its input still perform their complete live checks. Cursor identity includes the view and added filters; omitted filters preserve existing detailed cursors.

Each Run owns one internal `search_vector` PostgreSQL `tsvector`, with a GIN index and an empty default. No PostgreSQL extension, duplicate raw-text column or historical backfill is required. The vector is omitted from ordinary row reads and public views. Lexemes carry neither positions nor weights. Application tokenization uses the pinned Jieba 0.42.1 bundled dictionary with HMM disabled, search mode for documents and precise mode for queries, Unicode NFKC/case folding, and additional snake/camel identifier components in documents. Query terms are escaped literals combined with AND. Lexemes of 2048 UTF-8 bytes or more are omitted.

Only accepted message `text` parts, optional ordinary resume input, and this Run's visible root-assistant text are searchable. Tools, results, reasoning, JSON/attachment expansions, system content, compaction summaries, inline child output and inherited/imported history are excluded. Input is indexed in the Run-creation transaction; the dictionary is loaded before request processing, and that transaction performs only bounded in-memory excerpt tokenization. Subsequent changes use the single display-recording hook: completed assistant messages and incorporated user inputs are prepared outside a database session, then the vector and display pointer commit atomically. Failed/cancelled terminal display publication includes interrupted assistant text. A seal without a display write retains the last committed index. Partial streaming output is not indexed until completed/interrupted. No second index write occurs at seal.

Default excerpt budgets are 8 KiB per user message (6 KiB head, 2 KiB tail) and 16 KiB per assistant message (4 KiB head, 12 KiB tail). UTF-8 boundaries are preserved and the separated ends are tokenized independently; stored messages and model context are unchanged. Above a 512 KiB stripped-vector budget, evict oldest intermediate assistant messages whole until at most 384 KiB remains. Preserve the latest assistant message and user input; if necessary, shrink older user excerpts to one quarter, then evict older user messages except the first/latest. The same order enforces a default 512-message retention-ledger limit, bounding repeated identical messages that do not enlarge the vector. `run_search` settings expose these bounded budgets and require the target below the limit.

The private tail object keeps per-message terms, compact user terms and completed/pending display ordinals. Recovery restores this ledger without reindexing inherited history or resurrecting evicted messages. Runtime term reference counts remove a term only when no retained message references it. Failed transactions discard candidate caches; unchanged term sets skip the vector write. Changed vectors are still complete PostgreSQL values and incur normal MVCC/TOAST/GIN work; this is not an in-place delta update. Retention logs contain sizes/counts, never text.

## Independent conversation tools

`execution_control` is default disabled, including in Composer. `create_thread`, `send_thread_message` and `interrupt_run` are writes whose inherited permission is `ask`. All invoke the existing submission or interruption use case with the authenticated, Run-constrained principal and current workspace. Existing Agent, Session/App ownership, environment, archive and inbox checks remain authoritative. They impose no separate creator-only target policy and create no subagent relationship or automatic child-result delivery.

`create_thread` accepts an Agent, optional revision, first text message, idempotency key, optional existing Session ID or new Session title/labels, and optional normal initial environment mounts. Omitted Session selection creates a Session. Omitted mounts use normal Agent defaults. Caller history, MCP headers, context and bot-specific identity are not copied. `send_thread_message` accepts the target Thread, Agent/revision, text, `steer|next_run` delivery and idempotency key. Both return Session, Thread and entry IDs with entry state and nullable Run ID/state. Submission is distinct from execution completion; ordinary execution queries provide progress and output.

Creation and message submission retain principal/workspace idempotency and authority checks before replay. An exact retry reuses the original key and arguments; a mismatched request fails. Replays may expose later assignment or state. Audit records commit with each new mutation, recording the target Thread and entry and the calling Run/Attempt when present, without message content. Replays do not create another audit event.

`interrupt_run` returns Run ID, Thread ID, status and cancellation-request time. It cancels accepted work or asks running work to stop at a safe boundary; it preserves the existing sealed-outcome conflicts. Repeated cancellation requests are harmless and do not add duplicate audit events. Cancellation stops automatic queue advancement until an explicit action continues the Thread; interruption does not archive it or establish a bot-specific persistent pause. Bare Session/Run creation, fork, resume and bot-specific lifecycle controls are not part of this group.

## Model-visible execution identity

At each normal model request, the Service adds a `service-context` JSON block with `service_run_id` from the executing Run and, for known native targets, the current [Computer admission projection](06a-environment-management.md#model-visible-admission). This is the ID used as `run_id` in Service Run query APIs and tools; query guidance belongs in the built-in platform operations skill. The Harness context's `harness_run_id` identifies one Harness execution and is not a Service Run resource ID. These identifiers grant no additional authority.

Root agents and inline subagents receive the containing Service Run ID; their Harness execution IDs remain distinct. Recovery and handoff retain the Service Run ID, while a successor or separately scheduled child Run receives its own ID. Fresh context uses current execution bindings, leaving historical context unchanged under the [Harness projection contract](../a13n-harness/09-context-and-memory.md#eligible-requests-and-placement).

Accepted environment entries remain fixed, but a running Run may append named environments through [Agent-initiated connections](06-environments.md#agent-initiated-connections). The next root model request sees the updated environment context. Retained tool executions keep the environment snapshot visible when they were admitted.

## Request context

Message `options.context.headers` carries explicit business request headers independently of model settings. Service reads only this body field, never copies inbound HTTP headers. Names are lower-case and unique ignoring case. The map accepts at most 32 headers, each value at most 4096 printable ASCII characters, and at most 8192 bytes overall. Authentication and transport/protocol names are reserved; provider-specific protected names are excluded when forwarding to that target.

Submission persists explicit normalized context in the existing inbox options before worker execution. Each Thread's latest accepted Run owns its durable context head, independently of Harness checkpoints and completion provenance. A new Run with omitted context retains that head; an explicit object replaces the whole value, and `{"headers": {}}` clears it. Rejected or still-pending input does not advance the head. A fresh ordinary Thread or fork without submitted context starts empty. Inline and asynchronous children initially inherit the parent Run's snapshot; an async child then has its own Thread-local head. Retained-snapshot forks initially inherit the source context unless explicitly replaced. No additional table, column or Harness checkpoint field stores these headers.

Acceptance freezes the effective context in `Run.options`; every attempt reconstructs a read-only Harness `RequestContext`. Recovery and worker handoff within that Run retain the snapshot. New resume, handback and child/tool-result Runs bind the Thread's latest accepted context, even when their originating Run is older. Completion origin continues to own identity, revision and other inherited execution options; it never rolls context backward. A completion delivered to an already-active Run retains that Run's frozen context.

Snapshot Threads follow the same replace/preserve/clear rules for business context. Their immutable definition, execution policy, Run configuration and request limit remain independent.

Snapshot Runs compare steering options after resolving inherited request limits, so an explicit equal limit can join a Run whose source omitted it. Request idempotency still uses the submitted body.

A steer on an ordinary Thread with omitted context retains the accepted value. An equal explicit context can join; a different context remains queued for a later Run. Canonical request idempotency includes explicit normalized context, while omission preserves the pre-context request digest. Steering compares context separately from its other-options digest.

Authorized ordinary HTTP reads retain context. MCP responses omit it from typed Run, inbox, Schedule and occurrence options before pagination, text fragmentation or search. Projection does not alter persisted data or unrelated business JSON fields named `context`. Context is not automatically included in prompts, logs, history, shell environments or tool results. [Outbound forwarding](04-resources.md#request-context-forwarding) is controlled separately from tool access through `ctx.deps.request_context.headers`.

## Run configuration

Message `options.configuration` accepts the shared [Harness Run configuration](../a13n-harness/06-execution-context-and-lifecycle.md#run-configuration), independently of Agent revision overrides. Omission or null on a new Run selects `private_network_access` from the Session override, the effective Agent revision, then `providers.private_network_access`. Session create and update accept a nullable `private_network_access` override; null clears it, while omission on update keeps the existing value. Existing Sessions have no override. Steering retains the accepted snapshot on omission or null.

An explicit object selects its entire value; `{}` selects Harness defaults, including `private_network_access: deny`. `{allowed_hosts: null}` explicitly clears a hostname restriction for a new Run, while `{allowed_hosts: []}` denies every destination.

New admissions reject a resolved `allow_local` when the [operator ceiling](08-providers.md#outbound-endpoint-policy) is `deny`. Acceptance normalizes and freezes the configuration in `Run.options` alongside the resolved selection. Connections enforce the current ceiling even when reusing an accepted snapshot. Worker recovery, handoff, resume successors and child-result continuations retain it. Inline and async child Runs inherit the parent's configuration; their usage ceilings remain independently narrowed. Input URL materialization uses the accepted snapshot before entering Harness, including steering, recovered inputs and resume input.

A steer may omit configuration or match the active Run’s frozen value. `next_run` selects a new snapshot. Canonical request idempotency includes normalized configuration; the other-options steering digest excludes it and steering compares configuration separately.

### Skill policy

Service compiles [Skill catalog policy](04-resources.md#skill-catalog-policy) from each Run's effective Agent configuration. A Run override replaces the `skill_policy` section as a whole. Root Runs, named child Runs, and inline children each use their own effective Skill selection and policy. A dynamic child inherits the parent's policy with overrides restricted to its selected Skills. Catalog visibility resolves independently of materialization; a gate that inlines a Skill reads it through its bound file route, including the builtin text-only Host mount.

### Periodic budget enforcement

For new execution, Service reads the committed totals of matching, enabled `block` budgets for the Workspace, Agent, and executing principal. `spent >= limit_amount` refuses admission. The check reads a snapshot without acquiring a projection lock and does not reserve future usage: concurrent admitted work can exceed the limit. The refusal is `409 conflict` with `kind: budget`, `reason: budget_exceeded`, and the earliest matching `resets_at`. Service Account scope and spending details stay private.

Submission checks follow idempotency lookup, including for busy Threads. A background advance that encounters a budget refusal leaves the Inbox entry pending for a later scan. Explicit refusals roll back input acceptance. A rejected schedule occurrence fails without pausing its Schedule; a connector event records the refusal and remains eligible for manual retry.

Model dispatch, compaction, and paid MCP dispatch or poll check again before I/O. Refused model calls release the request-budget reservation and do not occupy a model dispatch. MCP cleanup and cancellation remain available. MCP App calls check the origin Run's Agent and the acting principal; refusal does not change the sealed Run. Realtime checks on ticket creation, redemption, and after flushing completed-turn accounting; a running connection ends at the turn boundary with `usage_limit_exceeded`.

### Execution policy

Agent `config.execution`, Thread `execution`, and message `options.execution` share optional command `environment` defaults and three independently optional control leaves: `tools.mode` (`inline` or `auto`), `tools.foreground_wait_seconds` (0–300 seconds), and `steering` (`boundary` or `immediate`). Each leaf resolves at acceptance in order: message override, Thread override, selected Agent revision, Host default. Service defaults are `auto`, the deployment's `tool_executions.foreground_wait_seconds` (5 seconds by default), and `immediate`.

Thread choices are sparse persistent overrides, including on `POST /threads`. They dynamically inherit the Agent selected by each new message. `PATCH /threads/{thread}` uses the ordinary `run` permission, Thread lock and `If-Match`: omitted leaves stay unchanged; null clears that leaf to inheritance; null `tools` clears both tool choices; null `execution` clears every override. Explicit `inline` and `boundary` disable their respective behaviors. A Run override never writes back to the Thread.

`execution.environment` is an optional string-to-string map of ordinary readable configuration, not secret storage. Each key resolves in increasing priority: frozen Environment recipe, selected Agent revision, Thread, message Run override, explicit command value. Service freezes only the Agent/Thread/Run overlay at acceptance; the selected mount supplies its already-frozen recipe at command dispatch. Names and values use the recipe's validation and platform-owned-name restrictions. Omitted/null maps inherit; an empty string explicitly sets an empty value. Thread PATCH replaces a supplied environment map in full; null or an empty map clears this layer. Removing a key exposes lower defaults, not an unset. Explicit command unsets retain provider semantics.

The Run overlay applies to foreground shell and background process starts on every selected mount, including inline children sharing this Run. It never updates the Environment recipe, compatibility fingerprint, global sandbox state or Host process environment. Provider allowlists and bound-secret protection still apply. Distinct names differing only by case remain distinct on case-sensitive targets; an ambiguous overlay is rejected at dispatch on case-insensitive targets, where callers must use consistent spelling. Async children inherit the parent Run's frozen execution policy. Ordinary forks resolve their selected Agent and explicit choices; retained-snapshot forks keep the snapshot Run's policy. Old records with no environment map keep their previous execution semantics and serialized identity.

Acceptance freezes the complete effective policy in `Run.options.execution`. Queued messages resolve when accepted, not when submitted. Recovery, handoff, resume, child-result and tool-result continuations keep the frozen policy. Ordinary new messages resolve afresh. Ordinary forks start with their selected Agent defaults and explicit choices. Async children inherit their parent Run's frozen execution policy; snapshot continuations and retained-snapshot forks keep it; inline children retain their existing inline execution boundary.

A steer may omit execution choices or restate matching leaves. Use `next_run` to select a different policy. Delivery selects the receiving Run; steering policy selects immediate or boundary delivery. Internal completion notifications always use boundary delivery. Tool mode and steering are independent, and an inline Run retains access to earlier retained executions and their controls. Host concurrency, retention and shutdown limits remain deployment settings.

## Tables

The tenant foreign-key rules in [03](03-tenancy.md#tenant-integrity) apply throughout. Payloads, outputs and options are bounded inline JSON; files a message refers to are assets ([04](04-resources.md)).

```
sessions
  id  organization_id  workspace_id  title NULL  origin JSONB NULL  labels  memory  auto_recreate_lost_environment  purpose  created_by_id  last_run_id NULL
  version  created_at  updated_at
  -- last_run_id and updated_at change without a version bump

threads
  id  organization_id  workspace_id  session_id  origin  origin_thread_id NULL
  origin_run_id NULL  origin_tool_call_id NULL  subagent NULL  agent_snapshot NULL
  current_run_id NULL  last_run_id NULL
  message_history  mcp_headers  execution NULL  labels  archived_at NULL  version  created_at  updated_at
  origin IN ('new', 'fork', 'child')
  CHECK (origin = 'new'   AND origin_thread_id, origin_run_id, origin_tool_call_id all NULL
      OR origin = 'fork'  AND origin_thread_id, origin_run_id set, origin_tool_call_id NULL
      OR origin = 'child' AND origin_thread_id, origin_run_id, origin_tool_call_id all set)
  CHECK ((origin = 'child') = (subagent IS NOT NULL))
  CHECK (origin = 'new' OR message_history = [])
  UNIQUE (origin_run_id, origin_tool_call_id) WHERE origin = 'child'

inbox_entries
  id  organization_id  workspace_id  thread_id  kind  delivery  position  principal_id
  authority  input  size  agent_id NULL  agent_revision_id NULL  options
  child_run_id NULL  origin_run_id NULL
  request_key NULL  request_digest NULL  request_kind NULL  request_target NULL
  status  assigned_run_id NULL  incorporated_checkpoint_seq NULL  failure NULL
  created_at  finished_at NULL
  kind IN ('message', 'child_result', 'child_message', 'tool_result', 'browser_handback', 'desktop_handback')
  delivery IN ('steer', 'next_run')
  status IN ('pending', 'assigned', 'consumed', 'failed', 'withdrawn')
  request_kind IN ('thread', 'message', 'fork', 'child_message')
  CHECK (position > 0 AND size >= 0)
  CHECK ((kind = 'message') = (agent_id IS NOT NULL))
  CHECK ((kind = 'child_result') = (child_run_id IS NOT NULL))
  CHECK ((kind <> 'message') = (origin_run_id IS NOT NULL))
  CHECK (status NOT IN ('assigned', 'consumed') OR assigned_run_id IS NOT NULL)
  CHECK (status <> 'pending' OR assigned_run_id IS NULL)
  CHECK ((status = 'consumed') = (incorporated_checkpoint_seq IS NOT NULL))
  CHECK ((status IN ('pending', 'assigned')) = (finished_at IS NULL))
  CHECK ((status = 'failed') = (failure IS NOT NULL))
  CHECK (request_key, request_digest, request_kind, request_target all set or all NULL)
  UNIQUE (thread_id, position) DEFERRABLE INITIALLY IMMEDIATE
  UNIQUE (workspace_id, principal_id, request_key) WHERE request_key IS NOT NULL
  UNIQUE (child_run_id) WHERE kind = 'child_result'

realtime_tickets
  digest PRIMARY KEY  workspace_id  expires_at  request
  INDEX (workspace_id, expires_at)

realtime_calls
  run_id PRIMARY KEY  transport  credential  provider_session NULL  hangup_retry_at NULL

runs
  id  organization_id  workspace_id  session_id  thread_id  agent_id  agent_revision_id
  revision_selection  principal_id  authority  options  options_digest  mcp_headers  environment_mounts
  memory_mounts  memory_cursors  browser_bindings  browser_binding NULL
  source_entry_id NULL  resume NULL  resumed_by_id NULL  request_key NULL  request_digest NULL
  trigger  lineage  parent_run_id NULL
  status  wait_reason NULL  pending NULL  cancel_requested_at NULL
  current_attempt_id NULL  available_at  attempts  max_attempts
  search_vector tsvector NOT NULL DEFAULT ''  -- GIN; internal derived search terms
  checkpoint NULL  tail NULL  output NULL  failure NULL  usage_at_seal NULL
  labels  started_at NULL  sealed_at NULL  version  created_at  updated_at
  revision_selection IN ('pinned', 'default', 'inherited', 'snapshot')
  trigger IN ('input', 'queued', 'resume', 'child_result', 'child_message', 'tool_result', 'browser_handback', 'desktop_handback', 'spawned', 'realtime')
  lineage IN ('root', 'continue', 'fork')
  status IN ('accepted', 'running', 'waiting', 'completed', 'failed', 'cancelled')
  wait_reason IN ('approval', 'call', 'multiple')
  CHECK ((source_entry_id IS NULL) = (trigger IN ('resume', 'realtime')))
  CHECK ((resume IS NULL) = (resumed_by_id IS NULL))
  CHECK ((request_key IS NULL) = (request_digest IS NULL))
  CHECK (request_key IS NULL OR resume IS NOT NULL)
  CHECK ((trigger = 'resume') = (resume IS NOT NULL))
  CHECK ((lineage = 'root') = (parent_run_id IS NULL))
  CHECK ((status IN ('waiting', 'completed', 'failed', 'cancelled')) = (sealed_at IS NOT NULL))
  CHECK ((status IN ('failed', 'cancelled')) = (failure IS NOT NULL))
  CHECK (status NOT IN ('waiting', 'completed') OR (checkpoint IS NOT NULL AND tail IS NOT NULL))
  CHECK ((status = 'waiting') = (wait_reason IS NOT NULL AND pending IS NOT NULL))
  CHECK ((status = 'running') = (current_attempt_id IS NOT NULL))
  CHECK (attempts BETWEEN 0 AND max_attempts)
  UNIQUE (thread_id) WHERE status IN ('accepted', 'running')
  UNIQUE (source_entry_id)
  UNIQUE (workspace_id, resumed_by_id, request_key) WHERE request_key IS NOT NULL

pending_answers (retired storage; retained for migration compatibility, unused by execution)
  run_id  tool_call_id  workspace_id  answer  answered_by_id
  request_key  request_digest  created_at
  PRIMARY KEY (run_id, tool_call_id)
  UNIQUE (workspace_id, answered_by_id, request_key)

run_attempts
  id  organization_id  workspace_id  run_id  number  status  start_reason
  replaces_attempt_id NULL  worker_id  worker_build  harness_run_id NULL
  lease_token_hash  lease_expires_at  heartbeat_at  yield_reason NULL  failure NULL
  created_at  started_at NULL  finished_at NULL  updated_at
  status IN ('leased', 'running', 'succeeded', 'yielded', 'failed', 'cancelled')
  start_reason IN ('initial', 'recovery', 'handoff')
  CHECK ((start_reason = 'initial') = (replaces_attempt_id IS NULL))
  CHECK ((status IN ('succeeded', 'yielded', 'failed', 'cancelled')) = (finished_at IS NOT NULL))
  UNIQUE (run_id, number)
  UNIQUE (run_id) WHERE status IN ('leased', 'running')
```

`usage_records` is owned by [07](07-facts-and-delivery.md#usage-records); `environments` and `thread_environments` by [06](06-environments.md).

Triggers enforce what a CHECK cannot:

- **Threads.** Imported `message_history` and `agent_snapshot` never change.
- **Entries.** Identity, principal, authority and replay evidence never change. A settled entry (`consumed`, `failed`, `withdrawn`) never changes. An assigned entry changes only its disposition. Legal transitions are pending → assigned | failed | withdrawn and assigned → pending | consumed | failed | withdrawn.
- **Runs.** An unsealed run changes only its progress columns (status, wait, pending set, cancellation, attempt, availability, pointers, memory cursors, output, failure, usage, labels, timestamps); its selection is frozen at acceptance. A sealed run changes only `labels`. Legal transitions are accepted → running | failed | cancelled and running → accepted | waiting | completed | failed | cancelled.
- **Attempts.** A finished attempt never changes, `harness_run_id` is set once, a running attempt never returns to leased, and an expired lease cannot be extended even before the expiry sweep closes it.
- **Pointers.** A deferred constraint trigger checks at commit that `current_run_id` is the thread's accepted or running run, `last_run_id` is sealed, and `current_attempt_id` is the run's live attempt.

`last_run_id` is the most recently sealed run, whatever its outcome: the history a successor continues. A run sealed before its first checkpoint leaves the state it started from, so continuation reads the nearest checkpoint along its parents. `runs.checkpoint` and `runs.tail` are typed pointers to immutable objects ([07](07-facts-and-delivery.md#checkpoints-and-display)); they move only in fenced worker transactions and freeze at seal. Changes confined to `checkpoint`, `tail`, `memory_cursors` and `search_vector` keep the run's version, so a checkpoint commit changes no run ETag.

`runs.options` holds the message's options frozen at acceptance (`labels`, `max_usage`, `overrides` with pins resolved), and the run's `labels` start as the options' labels. `runs.options_digest` is the SHA-256 of the canonical JSON of the options as the source submitted them; a resume or child-result successor inherits its origin's. `runs.mcp_headers` holds the thread's caller headers frozen at acceptance; no view shows them. `runs.environment_mounts` records individually frozen mount selections, including their directory, permission ceiling and Session binding/version. Acceptance installs the initial set; authorized [agent connections](06-environments.md#agent-initiated-connections) may append named mounts while running. `runs.memory_mounts` is the memory mount set frozen at acceptance, `[{name, memory_id, access, recall, space_id, roots}]` (Space identity and roots are absent on standalone mounts), and `runs.memory_cursors` holds, per memory and visible scope, the cursor of the memory context its committed history holds ([11](11-memory.md#execution)). `max_attempts` is `worker.max_attempts` at acceptance.

The thread `version` changes on every inbox, mount, pointer, header, label or archive change; inserting or updating entries and changing mounts bump it by trigger. It is the ETag for inbox, mount and header edits and the change signal of the [session stream](07-facts-and-delivery.md#the-session-stream).

## Submit and accept

Three requests submit a message. Each needs the `run` verb on the workspace and an `Idempotency-Key`:

| Request                                     | Creates                                                                        |
| ------------------------------------------- | ------------------------------------------------------------------------------ |
| `POST …/threads` (`NewThread`)              | A thread in the named session or a new one, its first entry and initial mounts |
| `POST …/threads/{thread}/inbox` (`Message`) | An entry on an open thread                                                     |
| `POST …/runs/{run}/fork` (`Fork`)           | A thread that continues from the run's history, and its first entry            |

A message names `agent_id`, optionally `agent_revision_id`, a `delivery` (`steer` by default, or `next_run`), `input` and options. The input contains 1–32 content parts: `text` (≤ 65536 characters), `asset`, `url` (plain http(s), ≤ 2048 characters, no user information) or `json` (depth ≤ 32). Options are `labels`, `max_usage.requests` (1–10000) and `overrides` ([04](04-resources.md)).

One transaction authorizes `run` and checks the idempotency key (known keys replay with HTTP 200 without revalidating, matching kind, target, and canonical body digest; mismatches return `conflict` `idempotency_key_reused`; concurrent identical keys roll back and replay the winner; [10](10-api.md#idempotency)). Otherwise it locks the thread, validates revision selection, assets, overrides, caller headers ([04](04-resources.md#caller-headers)), initial mounts ([06](06-environments.md#mounts), [11](11-memory.md#mounts)), file delivery ([files](#how-files-reach-the-model)), and capacity, appends the entry, and calls `accept`, returning HTTP 201 with `Submitted {thread, entry, run | null}` and the thread ETag. Missing named sessions return `not_found`; archived threads return `conflict` (`archived`).

When a Run is active, a new `steer` must match its Agent, revision, and options under the [assignment rules](#assignment-and-incorporation). An incompatible submission returns HTTP 409 (`details.kind=run`, `details.id` of the active Run, `details.reason=steer_incompatible`) without appending an entry. A `next_run` submission can choose different settings. Child results use their own origin-based eligibility.

Installed Apps can submit `Message` in-process using a configured service-account identity, either standalone or inside the caller's Service transaction (lock order: `organization → App → Thread`; kept short because the org lock serializes App submissions until commit). Automatic follow-up acquires the Thread acceptance lock, verifies the expected last Run, idle/unpaused state, and absence of higher-priority pending input, and never restarts failed or cancelled Threads.

### App attribution

Session provenance is copied to every root, child and fork Thread; a Run copies its Thread's `app_id` and `app_context`. A new root submitted over HTTP into an App-owned Session fails with `409 app_managed_session`; a matching App may submit a new root through its SDK. Inbox Entry provenance identifies the submitting App independently of Thread ownership. The Run's `trigger_app_id` identifies App-origin submission, including a scheduled Entry; direct operator input and Resume leave it null. A Thread-owned default, fresh or dedicated Environment inherits Thread provenance, and automatic replacement inherits the original Environment's provenance.

### Imported model context

`NewThread.message_history` optionally seeds a new thread with conversation content produced elsewhere; the default is `[]`. It is immutable, part of no view, and covered by the create request's idempotency digest. Message, fork, resume and thread-update requests do not accept it. Forks inherit their origin's checkpoint, including any imported context already in it; they do not copy the initial seed separately. Child threads start without imported history.

The wire format belongs to Pydantic AI's public model messages, not a parallel Service message model, prompt transcript or serialized Harness state. OpenAPI exposes JSON objects rather than generating the upstream type hierarchy for each client language. The Service parses them with `ModelMessagesTypeAdapter` and admits these completed conversation parts:

| Message `kind` | Permitted `parts` (`part_kind`) | Content fields                                                                                                    |
| -------------- | ------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `request`      | `user-prompt`                   | `content`: text or a sequence of strings and native `TextContent` objects                                         |
| `request`      | `tool-return`                   | `tool_name`, `tool_call_id`, `content`: JSON, `outcome`: `success` (default), `failed`, `denied` or `interrupted` |
| `response`     | `text`                          | `content`: text                                                                                                   |
| `response`     | `tool-call`                     | `tool_name`, `tool_call_id`, `args`: JSON object, a JSON string encoding an object, or null                       |

Native parsing and serialization own message fields and defaults, including timestamps, provider fields and usage. Other part kinds, instructions, system prompts, media and messages whose state is not `complete` are rejected. Native application metadata and Run/conversation identifiers may be retained for Thread readback, but are cleared from the worker's initial seed; imported metadata cannot mark Service inbox input as consumed. Imported usage is not Service accounting. The active Agent owns instructions and tools. A historical tool need not be installed: its call and result are model context, not a request to execute it.

History contains at most 256 messages and at most 262144 UTF-8 bytes of normalized submitted JSON, including any fields ignored by native parsing. Tool names and call IDs must not be blank. Call IDs are unique within the import. Every return must match an earlier unanswered call by ID and name. All calls must be resolved before a new user prompt, another response or the end of the history. Invalid history rejects the complete create request before any Thread, entry or Run is stored. Idempotency compares history as submitted, before native defaults such as timestamps are filled, so retrying the same request remains stable. Readback retains the submitted JSON values rather than inserting time-dependent native defaults. Initial-history storage preserves object-key order, including nested tool arguments and results: native provider adapters render these objects into model-visible strings. The immutable guard rejects order-only changes as well as value changes. Existing histories migrated from order-normalizing storage retain their already-stored order; their original submitted order cannot be recovered.

When no own or parent checkpoint exists, the worker constructs fresh Harness state with the imported native messages, then submits the first message input. Once a checkpoint exists, continuation restores it rather than importing again. A first Run that fails or is cancelled before its first checkpoint leaves the seed, so the next Run starts from the seed again. Import creates no historical Runs, inbox entries, display Items, usage charges, approval grants, pending calls or environment state. Thread provenance exposes what the caller supplied; it is not evidence that the Service executed that conversation.

### Inbox capacity

A thread's input usage is the count and input bytes (canonical JSON length) of its **pending plus assigned** entries. One predicate owns the comparison with `control.inbox_count` and `control.inbox_bytes`. Assignment and return to pending neither release nor acquire capacity; consumption, failure and withdrawal release it once. Recovery keeps assignments and their occupancy.

An append or pending edit that would exceed either limit is `rate_limited` with `Retry-After: 1` and details `{retry_after_seconds, count, bytes, limit_count, limit_bytes}`. A child result that does not fit stays in its outbox row and is deferred ([child runs](#child-runs)). Resume never enters the inbox, so a full inbox never blocks answering a wait.

### Source selection

`start_run` is the only function that creates a run. `accept` chooses a queued source and calls it; [resume](#waiting-cancel-and-fork) and [child spawn](#child-runs) call it with their own source.

| Thread condition                                            | Eligible source                                                                                     |
| ----------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| Archived, or an accepted or running run exists              | None                                                                                                |
| Last run waiting for any pending item                       | None; only [resume](#waiting-cancel-and-fork) continues it. Messages and child results stay pending |
| Otherwise                                                   | The lowest-position pending entry                                                                   |
| Latest sealed run failed or cancelled (paused), in addition | The explicit entry of the current submission, or an eligible external tool response                 |

Every waiting run requires an explicit resume, including a wait containing only questions. Ordinary messages and child results stay pending regardless of when they arrive; acceptance returns before scanning them. Once eligible, `accept` examines up to 16 pending entries per call. A permanent business refusal fails the entry in place with the refusal's code, or a conflict's reason, inside its own savepoint, and the next candidate is tried. A temporary refusal or internal error aborts the whole transaction instead. A new submission stores nothing; a previously committed pending entry remains pending for native acceptance to revisit. HTTP callers receive the original Service error. Atomic initial-resource acceptance still rolls back the complete new Thread on any refusal.

`start_run` starts from a loaded source: its principal, still valid with its frozen authority ([03](03-tenancy.md#execution-authority)); its revision, which is the pinned revision (`pinned`), the agent's default (`default`), the origin run's revision for resume and child-result sources (`inherited`), or the owning Thread's retained definition (`snapshot`); and its options, with a message's overrides validated against that revision and frozen. The submission's own entry is loaded by its validation in the same transaction, and every other source by `accept` or the operation that starts it. A resume or child-result successor inherits its origin's options, overrides included; options are never reconstructed from an editable entry, a changed default or a later thread edit. Under the thread lock, `start_run`:

1. Checks that the workspace is not archived (`disabled`).
2. Chooses the parent: the thread's last sealed run (`continue`), otherwise a fork thread's origin run (`fork`), otherwise none (`root`).
3. Freezes the environment mount set ([06](06-environments.md#mounts)) and the memory mount set, which at the thread's first acceptance first takes the agent's default memory mounts ([11](11-memory.md#mounts)), checks that each asset of a message source still reaches the model under the selected revision, frozen overrides and frozen mounts ([files](#how-files-reach-the-model)), and asks the admission policy ([09](09-runtime.md#extension-points)) to accept the run.
4. Inserts the accepted run with the thread's `mcp_headers` frozen into `runs.mcp_headers` and its parent's memory cursors for the memories still mounted under the same name, assigns the source entry when present, sets `threads.current_run_id` and the session's `last_run_id`, stages `run.accepted` webhooks ([07](07-facts-and-delivery.md#lifecycle-webhooks)) and registers the after-commit claim wakeup ([09](09-runtime.md#worker-claim-wakeups)).

The trigger records why the run started: `input` (the submission's own entry), `queued` (an earlier entry), `resume`, the kind of the internal entry that started it, `spawned` (a child's first run), or `realtime` (a redeemed voice session ticket).

### Submission failures and retries

Ordinary messages, Schedule occurrences and Connector events use the same existing-Thread preparation function: scoped lookup and acceptance lock, open-state and App ownership checks, then message validation and Inbox append with the caller's explicit execution authority. The caller owns its transaction, idempotency, source attribution and acceptance; Schedule delegation ceilings and occurrence markers remain intact.

Native submission and acceptance share temporary-error classification. `unavailable`, `rate_limited` and `request_timeout` are temporary. Conflicts require an explicit kind/reason match: Workspace `environment_limit` and Browser `browser_preparing` can resolve without changing the input. Unrecognized conflicts are not automatically retried. Database disconnects, serialization/deadlock conflicts, lock/statement timeouts, server shutdown/recovery and connection exhaustion can retry the whole transaction. Constraint violations, invalid SQL, authentication failures and unknown programming errors are not presumed temporary. An unexplained failure to accept an atomic first Run is an internal error, not proof of temporary capacity pressure.

Schedule and Connector dispatch use exponential backoff starting at five seconds, capped at five minutes, with 80–100% jitter. A finite nonnegative numeric `retry_after_seconds` is a minimum wait even when it exceeds that cap; invalid hints are ignored. Schedule deadlines and each source's attempt limit remain separate. After rollback, failure recording checks that the original source is still pending; a committed receipt wins over a lost commit response. Cancellation propagates and does not consume an attempt. Failed source records retain safe error codes and bounded machine reasons; diagnostic logs exclude exception messages, SQL and input contents.

A committed Inbox receipt is a successful handoff, including a message queued behind an active Run. Later acceptance or Run failure does not cause Schedule or Connector dispatch to append the message again. These retry rules do not apply to remote subscription creation or Agent tool/model calls.

### Editing queued input

Only the principal that submitted a pending message may edit it (`PATCH …/inbox/{entry}`: delivery, `input`, revision pin, options; an explicit null revision unpins). The edit is validated again under the entry's frozen authority and rechecks capacity; the request digest never changes. A changed delivery, revision pin, or normalized options rechecks active-run compatibility. An input-only edit preserves its delivery and can update an entry queued before a different Run started. Anyone with `run` may withdraw a pending entry (`DELETE`, which keeps a tombstone so the request key cannot be reused) or reorder the pending entries (`PUT …/inbox/order`, which must list exactly the pending entries, at most 512). All three require the thread `If-Match`. A non-pending entry is `conflict` (`entry_{status}`); editing a child result is `conflict` (`not_a_message`); editing another principal's entry is `forbidden`.

## Assignment and incorporation

```
pending ──accept / boundary──> assigned ──checkpoint commit──> consumed
   │                              │
   └──refused / withdrawn         ├──completed / waiting seal, not incorporated──> pending
                                  ├──same, thread archived──────────────────────> withdrawn
                                  └──failed / cancelled seal, not incorporated───> failed (run_ended)
```

The durable state is **assigned to a run**, not offered to an attempt. Recovery and handoff never change assignment.

At each safe boundary, in the transaction that commits its checkpoint under the lease, the worker assigns a FIFO batch of compatible pending entries, bounded by `worker.delivery_count` and `worker.delivery_bytes` and scanning at most `control.inbox_count`. Compatibility is checked before budgeting, so incompatible entries neither block nor consume the batch. A message is compatible when its delivery is `steer`, it names the run's agent, its revision pin is absent or equal to the run's, and either its options are the defaults (none given), which join whatever options the run started with, or the digest of its options as submitted equals the run's `options_digest`. Caller headers and principals take no part: anyone with `run` may steer, and the run keeps the principal and authority frozen at acceptance. A child message or result is compatible when its origin is this run or a sealed run. A `next_run` message or a steer queued before the active Run that no longer matches waits for a later Run.

Immediate-steering Runs also receive input while generation or tools are pending. After an input commit, a receiver in the same process wakes directly and uses the ordinary assignment and offer path. One shared worker scan finds pending user steers and child messages for registered Threads when a local wake is unavailable or missed; empty scans do not lock each active Run. Boundary-steering Runs use checkpoint delivery without an immediate-input listener. The wake is a hint: DB assignment, authority checks and checkpoint incorporation retain their existing ownership.

User and subagent messages share one worker offer path. Immediate message steering uses Harness best effort: request immediate handoff when available, otherwise accept queued input for the next safe boundary without cancelling or replaying the running tool. A native-readiness `steering_timeout` or `run_not_active` refusal has not accepted the input; the worker retains its assignment and FIFO position for a later boundary, recovery, or ordinary terminal continuation instead of failing the Run. Other steering errors retain their existing failure semantics. Acceptance alone does not mark an entry consumed.

The worker offers assigned entries to the Harness outside any transaction, before it acknowledges the boundary. A tool boundary waits for that acknowledgement, so a compatible entry already pending when the run reaches a tool boundary joins the model request that follows the tools. Each part reaches the model as follows: text as text, `json` as its JSON text, and an asset, read with the run principal's access, or a `url`'s content, fetched once by the worker through the endpoint policy ([08](08-providers.md#outbound-endpoint-policy)) and bounded by `providers.operation_seconds` and `providers.response_bytes`, as a [file](#how-files-reach-the-model). A child result is offered as a text notice. A `url` part that cannot be read is `invalid_argument` at `field` `content.{index}.url`: `reason` `endpoint_denied` for an address the policy refuses, `http_status` (with `status`) for a definitive status other than 200, and `unreadable` for another unreadable answer. A network error, a timeout or a status 408, 429, 500, 502, 503 or 504 is `unavailable` (dependency `url`): the attempt fails, and a later attempt fetches again.

A steer whose content cannot be read, such as one naming an asset that is no longer usable, fails alone with the refusal's code and the run continues without it, whether it is offered at a boundary or again by a recovered attempt. Only the run's own source entry fails the run when it cannot be read, and an `unavailable` read ends the attempt instead. An attempt whose initial entries all fail alone ends as `unavailable` too, and the next continues without them.

### Turn reminder

The model reads the current state in each request, but not that its history no longer describes it. When something changed since the run whose state this run continues, the nearest checkpoint along its parents, the run's initial input starts with one `display: false` text, the turn reminder. It lists each change under one heading inside `<system-reminder>` tags, and its source ID is `a13n.service.reminder`, so a client can tell it apart from a message. It names:

- each mount name that now names another instance, such as a new primary sandbox after an idle delete ([06](06-environments.md#idle-policy)), or none. Files and processes from earlier turns are not in the new instance.

A waiting run is not active use, so its resume may find a change too. A resume that carries only call results takes the reminder as its whole input: the approved calls run in the current mounts, and the model reads the reminder with their results. Once a model request carries the reminder, a recovered attempt does not repeat it.

### How files reach the model

An asset or a `url`'s content is a file with a name (a URL's is the last segment of its path) and a media type (an asset's `content_type`, a URL's `Content-Type` without parameters). It reaches the model in the first way that applies:

1. **Native.** A model with `image_understanding` reads PNG, JPEG, WebP, and GIF natively. Ordinary model requests with [Harness image preparation](../a13n-harness/16-input-model-and-output.md#request-and-history-filters) enabled also admit AVIF, BMP, TIFF, HEIC, and HEIF. The Service attaches the original bytes without requiring an environment; Harness prepares the format for each model attempt. For ordinary requests, `audio_understanding` admits the [canonical audio MIME types](../a13n-harness/16-input-model-and-output.md#audio-inputs) that the serving Model's resolved transport profile accepts, up to the raw equivalent of its per-file audio budget; `video_understanding` admits `video/mp4`, `video/webm`, `video/quicktime`, `video/mpeg`, `video/x-matroska`, `video/x-flv`, `video/x-ms-wmv` and `video/3gpp`; `document_understanding` admits `application/pdf`. Other types take the ways below.
2. **File understanding.** An ordinary Agent revision with `file_understanding.enabled` admits these image, PDF, audio, and video types as canonical binary content when it has a compatible `media_understanding` reader authorized for the Run, even without a primary environment. The reader must be different from the serving model. Admission accounts for adapter file-input limits and enabled reader image preparation. For audio, the serving transport profile must explicitly reject the normalized format and the reader's resolved transport profile must accept it. Static model profiles and explicit overrides resolve these checks without opening model clients. A document reader declares `document_understanding`. The source limit is 100 MiB for images and 16 MiB for PDF, audio, and video. Video also observes the serving model's per-file video byte budget. [Harness request projection](../a13n-harness/16-input-model-and-output.md#file-understanding) applies its own request limits and model-call checks. Service uses the revision's authorized reader or the authorized workspace default, with no worker-environment fallback. Without opt-in or a suitable reader, the remaining rules apply.
3. **Text.** A text file (`text/*`, JSON, XML, YAML, JavaScript and the `+json` and `+xml` suffixes) of at most 65536 bytes is inlined, decoded with the charset its `Content-Type` declares (UTF-8 otherwise, and always for an asset) and headed by its name, media type and size. A URL's longer text is inlined truncated to its first 65536 bytes, with a note saying so, when the run has no primary environment.
4. **Placed file.** Any other file is written into the run's primary environment (mount `workspace`) at `.a13n/attachments/{SHA-256 of its bytes}/{name}`, and the model reads a reference naming the file, its media type, size, alias and resolved path. The name is one path segment: control characters are left out, `/` becomes `_`, a name longer than 200 UTF-8 bytes is cut to that length keeping its extension, and an empty, `.` or `..` name becomes `attachment`. The environment's file tools read the file from there, an image, audio or video file through the agent's media-understanding model when its own model cannot ([04](04-resources.md#models)). A file already at the path with the attachment's size is left as it is, so an entry offered again by a recovered attempt, or a later message naming the same bytes, writes nothing twice; a file of another size, such as a copy the run changed, is written again. A placed file lives only in that environment: a thread whose primary environment is replaced, or a fork with fresh environments, no longer has it. A write the environment refuses as invalid, denied, conflicting, too large or unsupported is `invalid_argument` at the part's `field` with `reason` `placement_refused` and the environment's `code`; any other failed write is `unavailable`, and a later attempt places the file again.

An attempt reads initial input files after Harness registers its Environment mounts, and reads a steer's files before offering it. Files are processed one at a time, and only placement into an environment requests that mount's readiness: an asset's bytes are read only for native or reader-backed content, inline text, or a write, and none are kept once the model's content is built. Inline text and references are marked `display: false`; viewers see the attachment the payload names. A file the run can take in none of these ways is `invalid_argument` at `field` `content.{index}.asset_id` or `content.{index}.url`, with `reason` `environment_required` and its `media_type`. An asset is checked when its message is submitted or edited, against the model of the revision and overrides it names and a primary environment the thread mounts or acceptance would reserve from the agent's template, and again at acceptance, where a refusal fails the entry in place. A URL's content is known only when the worker fetches it.

Incorporation is proven by the exported state: an entry counts as incorporated once its ID is among the steering inputs recorded in the Harness message history. Entries offered as an attempt's initial input (the source entry, or the still-assigned entries a recovered attempt offers again) count once its first model boundary has passed. Enqueuing, observer events and an empty queue are not evidence.

The **checkpoint commit** first publishes the complete state, the display tail and any pages it fills as new immutable objects, outside any session. One short transaction then locks thread → run → attempt, proves the lease, requires `runs.checkpoint` and `runs.tail` to still be what this attempt last committed, moves both pointers, catalogues the new pages, stores the memory cursors of the committed history ([11](11-memory.md#execution)), marks the incorporated entries `consumed` with `incorporated_checkpoint_seq`, and ingests any pending legacy usage records. Current usage contributions are reported independently and may already be durable ahead of this checkpoint ([07](07-facts-and-delivery.md#usage-records)). The commit is the checkpoint's durability point: input incorporation cannot run ahead of or behind the state it describes, and inbox capacity is released once. [07](07-facts-and-delivery.md#checkpoints-and-display) owns the objects and their cleanup.

On recovery the new attempt reads the pointers, loads the named objects and attempts bounded cleanup of unreferenced objects before delivering input or entering the Harness. Consumed entries are in the restored state; only still-assigned entries are offered again, once per Harness instance. Without a checkpoint the attempt starts from the nearest checkpoint along its parents, whatever their outcome, forked into this thread when it belongs to another, or from the thread's imported initial context (empty by default), then offers the source entry or applies the resume results and optional input. Incorporation after the last committed checkpoint can be replayed.

Checkpoint requests are private Host control, independent of public Harness event delivery. Each boundary freezes state, delivered memory cursors and matching display together, then hands that immutable cut to one serial asynchronous writer through a bounded channel. Model execution may overlap checkpoint I/O except for desktop-enabled Runs, whose model admission waits for the checkpoint and pause check; tool execution waits for the commit and steer delivery. Public stream filtering, projection or consumption cannot acknowledge a checkpoint. Writer failure or cancellation stops execution and releases waiting tools without granting permission for effects. Staged writes and steering finish before native scope teardown, while the Environment remains available, and before terminal display and final commit. Once native execution ends, new steer delivery stops and unconsumed steers remain available for continuation; already-started attachment reads finish before Environment teardown. Handoff at a committed model boundary discards later queued checkpoints without acknowledging their tools, preserving that model cut for recovery. A producer observer performs no persistence I/O.

Before a tool executes, the tool boundary commits a checkpoint and waits for it, so the call exists durably (in state and as an in-progress display item) before it can have an effect. Parallel calls of one model response share one commit. Execution uses the Harness's declared tool recovery: a recovered attempt closes undeclared pending calls with unknown-effect results, and a model can still request another call, so tool approval and idempotence remain necessary. A run without a checkpoint of its own whose parent failed or was cancelled uses `never` recovery instead: each call its baseline left without a result, which the parent may have started, gets an interrupted result and none runs again, and the run's input follows those results.

A direct `POST /threads` with initial Browser bindings, or a fresh-Thread Schedule dispatch with initial Environment mounts or Browser bindings, commits the Thread and first Entry only with an accepted first Run. A direct request without initial Browser bindings and a Schedule with only Run-specific `options.environment` retain ordinary submission semantics: an acceptance refusal can leave a failed Entry without a Run.

## Claim, heartbeat and authority

A worker scans every `worker.scan_seconds` and wakes early on a Redis marker ([09](09-runtime.md#worker-claim-wakeups)). With free capacity among its `worker.slots`, it selects due accepted runs with `FOR UPDATE SKIP LOCKED` and, in one transaction per batch, inserts a `leased` attempt with a fresh token and a lease of `worker.lease_seconds`, sets the run `running` and stages `run.running` and `run_attempt.leased` webhooks. `start_reason` is `initial` for the first attempt, `handoff` after a yielded attempt and `recovery` otherwise. Every attempt except a handoff's successor increments `runs.attempts`, so `attempts` counts charged attempts and the attempt list holds one more row per handoff. The attempt becomes `running` and records `harness_run_id` when the Harness run starts (`run_attempt.running`).

Claim takes run → attempt → execution context and never the Thread row; archive and interrupt take thread → run, so the run lock arbitrates between them. A Thread's execution context colocates overlapping attempts and retained Environment work on one worker. Existing unexpired attempt and retained-execution leases maintain this affinity; an idle context has no independent lease or heartbeat. Claim filters another live owner before applying the batch limit. Once no live lease remains, a successor claims the context and advances its ownership generation. Claim does not recheck cancellation or archive: interrupt and archive seal an accepted run at once, so an accepted run never carries a cancellation request. A run is claimable only when the checkpoint it continues from (its own, or before its first commit its parent's) has a format no newer than the worker's, so a newer format waits for a worker that reads it; supported older formats are read and upgraded at the next checkpoint, while unsupported older formats are claimed and fail with `checkpoint_incompatible`.

The final primary model uses a realtime API exactly when the Run trigger is `realtime`. This trigger starts directly from ticket redemption, has no source Inbox entry or resume payload, and uses a dedicated realtime Worker slot. A lost realtime Attempt seals its Run at lease expiry. Realtime Runs end on handoff or other recovery instead of creating a successor Attempt. A new connection can continue the Thread from its committed history. [Realtime conversations](09-runtime.md#realtime-conversations) owns the transport and startup deadline.

A claim batch is atomic: attempt creation, run updates, lifecycle deliveries and takeover cleanup intents commit together. Any failure, including a deferred constraint failure at commit, rolls back the entire batch; there is no per-run fallback. Leases and successful-claim observations are published only after commit. A failed claim is logged and retried after one scan interval without disturbing running attempts.

One predicate, evaluated after the relevant locks with fresh database time, proves a worker still holds its attempt:

```
run.status = running
AND run.current_attempt_id = attempt.id
AND attempt.status IN (leased, running)
AND attempt.worker_id = caller.worker_id
AND attempt.lease_token_hash = hash(caller.token)
AND attempt.lease_expires_at > clock_timestamp()
```

Attempt-owned mutations use it: checkpoint commits, steer assignment, child operations, environment preparation, lease extension and the worker's seal. A stale worker cannot revive an expired lease even before the sweep. Already-admitted [retained tool executions](#retained-tool-executions) use their independent owner lease for dependent calls and resource access; this never authorizes checkpoint commits or sealing an ended Run. Usage ingested outside a checkpoint commit records a past charge and is scoped to its attempt without either live predicate.

One supervisor task per worker polls every `worker.authority_seconds` for all its running attempts in one transaction, whose statements do not grow with their number. It reads cancellation and each run's authority without locks, and extends from database time the leases with no more than two thirds left. An extension proves the predicate with the attempt row locked and skips a row another transaction holds, so a poll never waits on an execution's own writes; a skipped lease stays due for the next poll. Planning an attempt checks the same authority before execution starts: the workspace is not archived, the principal is active and its current grants allow the frozen authority to run the run. A cancellation request stops execution with a cancelled outcome. An authority check that fails for any reason other than `unavailable` fails the run with `authority_revoked`; `unavailable` fails the poll, which then extends nothing. A renewal not confirmed within one interval has failed; once less than a third of the lease remains unrenewed, new paid calls are refused and the attempt is cancelled, and the run recovers after its lease expires.

The `expire_leases` sweep ([09](09-runtime.md#sweeps)) locks thread → run → attempt, skipping an item and releasing its acquired locks if any row is held elsewhere. After acquiring all locks it rechecks that the attempt is still current and expired using fresh database time, and recovers the run with `lease_expired`. Each pass visits at most `control.sweep_batch` candidates in rotating `(lease_expires_at, attempt_id)` order, so locked or failing candidates cannot monopolize the batch. Scan progress is process-local, advances before each item, and restarts from the oldest candidates after reaching the end or restarting the process. A sweep item that fails is logged and retried on a later rotation; cancellation rolls back its uncommitted changes. No sweep guesses what inputs a dead worker saw.

## Execute

Execution holds no database session across external I/O. An attempt:

1. Checks the run's authority as renewal does ([claim, heartbeat and authority](#claim-heartbeat-and-authority); `authority_revoked` otherwise), resolves the frozen revision with its overrides, connections, host capabilities and mounted memories ([11](11-memory.md#execution)), and reads the assigned entries and the requests already recorded against `max_usage`.
2. Attempts bounded cleanup of unreferenced objects of the run, then loads its own checkpoint or builds the initial state ([assignment and incorporation](#assignment-and-incorporation)).
3. Constructs inert sources for the frozen mounts ([06](06-environments.md#execution)); `lazy_environment` selects on-demand, warmup, or eager instance preparation. In all three modes, Harness opens execution connections on first dependent use. A drain while waiting for eager preparation yields the attempt as a handoff.
4. Opens the run's host outside any session, with a store for each mounted record memory ([11](11-memory.md#execution)), and streams the Harness run. Every paid dispatch (model requests including inline children, connection tools, web operations) first passes the call check: cancellation, lease renewal, the request limit (`usage_limit_exceeded`) and the admission policy's `proceed` ([09](09-runtime.md#extension-points)). A refusal becomes the run's outcome. A model request names the model it selected by its ID ([04](04-resources.md#models)); the check admits it as that model and keeps the model under the call's ID for its usage records.
5. At each safe boundary commits a checkpoint and assigns steers in one transaction, emits a stream boundary ([07](07-facts-and-delivery.md#the-session-stream)), offers the steers and then acknowledges the boundary. An ordinary boundary before a model request does not wait for the acknowledgement; an context recovery boundary waits for its fenced checkpoint commit before dispatch; a boundary before tool execution does, so the tools run after both the commit and the steer delivery.
6. Ends: a completed or waiting result commits a final checkpoint and seals the outcome in the same transaction; a failed or cancelled result seals with the display's interrupted tail; a handoff yields.

Output larger than `worker.output_bytes` fails the run with `payload_too_large`. An attempt that ends, is cancelled or loses its lease records its usage not yet committed with a checkpoint in one write, shielded from cancellation and bounded by `database.statement_timeout`. An object write never starts within `objects.timeout` of the local lease deadline, so a stale attempt's writes land before a takeover can clean the run's objects; a commit that would start that late ends the attempt instead.

**Service tools.** The Service's own agent tools, `publish_asset` ([04](04-resources.md#uploads-and-assets)) and the async subagent tools ([child runs](#child-runs)), act under the run's principal and authority. A refused operation fails only its tool call, which the model reads and can recover from; an `unavailable` dependency ends the attempt, and a later attempt retries. Platform tools ([04](04-resources.md#agent-composer)) are HTTP operations under the Run credential and return the response as the tool result.

When a worker drains for shutdown, each attempt yields at its next model boundary (`yield_reason = handoff`), where the in-flight request can simply be sent again; the drain waits up to `worker.drain_seconds`. A wait for mounts yields at once and a wait for children returns early, so the attempt reaches its next boundary. A yielded run is immediately due and spends no attempt.

## Background compaction

Ordinary conversation threads use Harness background compaction when their Agent revision enables `background_compaction.enabled`, which defaults to `false`. The revision's `background_compaction.blocking_threshold` defaults to `0.95`: latest model-response usage at or above that share of the window waits for existing work or compacts synchronously when none exists and the common compaction trigger is reached. A trigger at or above the blocking line leaves no asynchronous interval. Inline and asynchronous child agents compact synchronously. Service supplies the `CompactionOperator`; Harness owns prefix capture, complete suffix preservation, generation retries, usage-based mode selection, synchronous fallback, result application and runtime restoration under its [compaction contract](../a13n-harness/09-context-and-memory.md#background-execution-and-result-application).

Admission freezes the originating model selection, request context and Run configuration, and persists the input under the current Attempt's authority before starting generation. The worker opens independent model clients and a separate usage scope. Each summary dispatch rechecks current principal and workspace authority against the originating Run's accepted ceiling, model/provider eligibility and the shared [request budget](07-facts-and-delivery.md#model-request-admission). Original outbound restrictions apply to both endpoint access and native media. An input exceeding `objects.max_bytes` declines background admission and enters Harness's synchronous fallback for that Run.

Generation has its own secret owner lease. Parent completion, cancellation, handoff and cancellation of a foreground waiter leave it running. Archive fences the operation and stops generation on its next owner check. Owner loss produces a retained failed observation; another worker never replays that background request. Publication retries reuse the generated result. The result becomes visible only after its object reference and ready status commit in PostgreSQL.

An active Run observes completion at eligible Harness boundaries. A subsequent Run loads its selected checkpoint and any ready result together as `previous_state` and `compaction_result`; Service never rewrites a sealed checkpoint to apply a summary. Disabling new background generation preserves delivery of already retained results. A fork consults only its destination Thread's operation, so it cannot inherit the source Thread's pending work.

Before publishing a checkpoint, Service derives the applied or skipped disposition from that exact frozen state through `compaction_disposition`. Checkpoint pointer publication, operation settlement and cleanup intent share one lease-fenced transaction. Rollback preserves the operation for redelivery. A failed or cancelled Run without a matching committed checkpoint does not acknowledge it. Generation status and checkpoint disposition remain independent [durable facts](07-facts-and-delivery.md#background-compaction-facts).

## Context recovery

Service binds Harness's [context recovery scope](../a13n-harness/09-context-and-memory.md#context-recovery) to the durable run ID, which remains stable across worker attempts. The reconstructed history and consumed allowance travel in the existing Harness checkpoint. While context recovery is pending, the model boundary waits for the existing lease-fenced checkpoint writer to commit before dispatch. Commit failure or loss of authority prevents dispatch. A takeover restores the same allowance and cannot begin another reconstruction cycle for that run.

Service inherits the default Harness context recovery policy as trusted runtime behavior, independent of Agent revision compaction settings. Primary and summary requests retain ordinary authorization and shared request-budget checks. Service supplies `.a13n/history/<thread-id>/` in the primary Environment for best-effort historical transcripts. Files follow that Environment's actual lifetime, independently of durable checkpoint storage. Unavailable storage or readers leave explicit loss notices and do not veto reconstruction. Existing display persistence retains recovery diagnostics and warnings after success; every trigger requires immediate root-cause investigation.

## Retained tool executions

MCP connections can opt in to SEP-2663 with `config.durable_tasks`. After foreground release or worker loss, a control sweep claims the Tool Execution lease, checks the originating connection authority, and polls the saved task handle outside the database transaction. Input-required handles wait for input, cancellation, or expiry. Terminal results use the retained Tool Execution outbox.

Harness owns the actual invocation, coroutine and native process handle. Each worker holds one Harness tool execution runtime across its attempts; Service supplies durable storage, independent owner leases, Thread-wide ordering and completion delivery. Releasing the foreground wait returns an execution receipt while the original invocation continues. Completing or handing off a Run does not finish its retained tools. Later Runs share the Thread's live execution-context owner while Environment work remains active; otherwise another worker may claim the context.

A retained CodeAct execution is the whole original evaluation, including nested awaits. Its runtime bindings and clients remain on the admitting worker until cleanup finishes. Explicit CodeAct `store`/`load`/`forget` values have one PostgreSQL owner per Thread; writes survive Run checkpoint changes and later evaluation failure. Temporary interpreter bindings remain local. A later Run never replaces shared values with a stale checkpoint snapshot. Workers cache committed values in memory after a successful write or read. Reads check the PostgreSQL row version and fetch the values on a cold or outdated cache, so a foreground Run observes keys that a retained execution updates or deletes.

### Worker ownership and lifetime

Admission durably records the invocation under the current Attempt lease before effects start. Thereafter, only its current worker incarnation and secret lease may publish progress or a terminal result. A successor may claim a recoverable native Shell after relinquishment or lease expiry, replacing the secret lease before reconnecting. Its renewable lease is independent of the originating Run's status. Dependent calls recheck current principal authority against the original accepted ceiling, cancellation and the retained lease. The worker renews leases while cancellation cleanup is running. New calls are refused after cancellation, revocation or lease loss; accepted effects may already have happened. Cancellation and principal revocation still permit the original invocation's bounded process termination, wait and release while its retained lease remains valid. Cleanup does not authorize new effects, another owner, or an expired lease.

Only locally active invocations, including their cleanup and terminal publication, renew owner leases. Each invocation keeps its own last-confirmed lease deadline; a successful heartbeat for other calls cannot extend it. Missing, expired or reconciled ownership yields recoverable native Shell supervision without terminating the original process; other invocations undergo cancellation and bounded worker fencing. Exhausted terminal-publication retries stop new worker admission and renewal of the locally finished call, allowing durable owner-loss reconciliation. A known initial admission rejection creates no durable execution and releases only that local admission; uncertain storage outcomes remain fail-closed.

| Boundary                                     | Retained execution behavior                                                                                                                                                                       |
| -------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Foreground wait ends or input steers the Run | The original task continues; the receipt is not a result                                                                                                                                          |
| Originating Run completes or hands off       | Its retained resources and calls remain live                                                                                                                                                      |
| Originating Run is interrupted               | Request best-effort cancellation of its retained calls; late results remain readable without waking the conversation                                                                              |
| A later Run is interrupted                   | Cancel that Run's calls, not tools from older Runs                                                                                                                                                |
| Explicit execution cancellation              | Record the request; terminal status follows actual completion and cleanup                                                                                                                         |
| Worker shutdown                              | Yield recoverable native Shell supervision; other invocations receive natural-completion grace followed by bounded cancellation/finalization ([09](09-runtime.md#startup-readiness-and-shutdown)) |
| Owner lease expires                          | Reconnect recoverable native Shells under a new fenced owner; other invocations become `lost` with unknown effects. Never replay the original invocation                                          |

An execution retains its frozen Environment mounts as active use until terminal publication or owner-loss reconciliation. A native Shell awaiting takeover remains active use even after its lease expires. Native completion is published durably before releasing its original process handle; the same live owner lease permits that final cleanup. Cancellation acceptance alone cannot release a mount. Host clients, Toolsets, Environment execution scopes and nested bindings close only when all retained users release them.

Archiving a Thread requests cancellation of every nonterminal worker-backed execution in that Thread, including calls from older completed Runs. Archive and initial admission serialize on the Thread lock, so a late admission cannot escape cancellation.

Explicit Thread-ordering opt-ins span workers and attempts under the [Harness execution contract](../a13n-harness/07-tool-execution.md#host-held-tool-executions). The native per-tool batch flag does not opt into that wider ordering. The same normalized intent governs both local calls and the durable older-attempt gate: an explicitly sequential call waits for all earlier active invocations; a later ordinary call waits for earlier explicit sequential ones. Ordinary calls may otherwise overlap, including independent CodeAct/browser work after a live Shell receipt. A retained call stays `queued` while waiting for these barriers and becomes `running` only when dispatch may begin. Recovery recognizes admitted tool-call identities and returns their retained receipt or outcome instead of replaying them, even when the Run checkpoint still shows a pending call.

### Native Shell recovery

Before native start, Service persists the original Environment mounts, frozen Run configuration and Shell start correlation independently of Run checkpoints. After start, it records the original Device generation, Session and process identity. A worker scanner claims these executions independently of Run slots, including when their originating Runs have already sealed. Recovery restores supervision of that exact process, its original output and its persisted Thread-ordering intent; it does not reconstruct or replay an arbitrary Python or CodeAct invocation. The durable sequential column remains authoritative for existing rows, including legacy record JSON without the flag. Older rows retain their recorded barriers because native-declaration and global-policy provenance cannot be reconstructed reliably; new admissions persist the normalized explicit intent.

A lost start response is resolved through the original Session's start correlation. An unavailable transport leaves recovery pending. Suspended recovery releases its local execution slot and defers the next claim by `worker.lease_seconds` through the existing tool lease deadline; worker shutdown makes the released work immediately claimable. Unreachability alone never proves that the native process was lost. A definitively missing Session, Device generation or process produces a terminal unavailable/lost outcome without issuing another start. Recovery opens only the originally captured target, requires it to remain ready, and never provisions or starts a replacement Environment. Current revocation or durable cancellation permits bounded cleanup of the original process, not new work. Session ownership and native handles remain private Host facts.

### Shell control

A later Run addresses the existing execution by exact Thread and execution ID. The caller's current frozen Environment mounts and current execution permissions authorize each inspect, poll, input or signal operation. The original Run's mount ceiling does not become a second caller ceiling. The original owner separately proves its retained lease and target identity before dispatching to the native handle; it does not reopen the process or re-enter an expired originating Run guard. Caller guards surround remote dispatch. Routing uses bounded, single-send requests ([09](09-runtime.md#redis)); an uncertain mutation reports an unknown outcome and is never resent automatically. An absent owner transport reports unavailable with `dispatch_stage = pre_dispatch`, rather than claiming that a live execution has settled.

The owning worker coalesces its existing Shell observations into a bounded Redis output cache, reading from the last observed byte offsets and publishing new bounded blocks with capture metadata about once per second. Unchanged observations refresh expiry without resending output. Both byte count and block count are bounded; skipped publication intervals merge deltas within those bounds. Metadata and changed blocks become visible atomically. Lost cache keys are reseeded from the bounded owner-local window. Publication runs independently of invocation and owner-lease renewal. Cross-worker description, inspection and zero-time output polls use the cache after checking current DB eligibility and caller permissions. Cache misses, expiry and uncovered offsets fall back to the original owner's read path; input, signal and positive-time waits use the owner path directly. Original byte offsets and capture evidence survive caching, including retained-range gaps and unknown producer counts. Cached output neither acknowledges result delivery nor changes execution state. DB terminal state takes precedence over stale cache entries; final results retain the object-storage publication path below.

### Human observation

Workspace readers inspect executions by exact Thread and execution ID through a read-only observation endpoint. It returns durable execution metadata and a bounded Shell stdout/stderr preview with process phase, cleanup, exit code, producer counts and truncation evidence. Live previews use the existing owner output cache; they never impersonate an active Run or send process controls. Missing or expired cache data and invalid owner leases report unavailable, not completion. Durable terminal state takes precedence over cached observations and uses the immutable retained result when available. Human observation neither mutates execution state nor acknowledges Agent delivery.

### Results and delivery

Worker-backed terminal publication persists the Harness result, retry prompt and spill content as an immutable object, then commits its pointer and one deduplicated `tool_result` outbox intent for a released foreground call. Service owns the completion notice. Its model input keeps the inbox entry ID for consumption and identifies the completed execution for Harness notification suppression. Inspection of status and result availability does not consume the result. Agent result retrieval and first mailbox delivery acknowledge it. Managed inline Findings analyses instead acknowledge native results only in the transaction committing their answering checkpoint; foreground reconciliation never starts delivered retention early. They restore retained results in the same Run and suppress completion-triggered inbox successors, as specified in [Findings and analysis](07-facts-and-delivery.md#findings-and-analysis). Human HTTP inspection, including result reads and automatic observation refresh, never acknowledges delivery, shortens retention or suppresses the completion notification. Worker-backed notices carry the execution ID, tool name and status; full errors and retry prompts remain in the retained result. Recovery and late foreground release reuse the existing outbox intent without resetting an active claim or settled delivery. Delivery requires a current outbox claim, participates in inbox capacity, and appends at most once. A full inbox defers delivery without acknowledging it. Normal acceptance determines whether a hint steers active work or starts a successor; paused and waiting Threads retain their ordinary rules. An archived Thread suppresses automatic continuation; an interrupted origin also suppresses worker-backed completions.

Results expire at the earlier of completion plus `tool_executions.max_retention_seconds` and first delivery plus `tool_executions.delivered_retention_seconds`. Repeated reads do not extend retention. Expired records disappear from public reads; bounded cleanup removes payload bytes while retaining invocation identity evidence against replay. Active executions have no result-expiry deadline. Late usage retains the original Run/Attempt attribution and follows [usage records](07-facts-and-delivery.md#usage-records), without rewriting `usage_at_seal`.

```
tool_executions
  id  organization_id  workspace_id  thread_id  run_id  attempt_id  worker_id NULL
  lease_token_hash NULL  lease_expires_at NULL  status  sequential  record  environment_mounts
  shell NULL  mcp_task NULL  external NULL  result_ref NULL  payload_pruned  created_at  completed_at NULL
  cancel_requested_at NULL  first_delivered_at NULL  expires_at NULL
  status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'lost')
  CHECK ((status IN ('queued', 'running')) = (completed_at IS NULL))
  CHECK ((completed_at IS NULL) = (expires_at IS NULL))

thread_execution_contexts
  thread_id PRIMARY KEY  organization_id  workspace_id
  worker_id NULL  generation

thread_codeact
  thread_id PRIMARY KEY  values
```

Thread-scoped list, detail and result queries require `read`; cancellation requires `run`. Lists use newest-first `(created_at, id)` pagination with optional originating Service `run_id`, `active`, and `kind` filters (`shell`, `mcp_task`, `external`). Views retain Harness execution identity and expose Service Run, Attempt and worker correlation, never lease secrets. Result reads use bounded versioned text fragments. Cancellation returns 202 with the current observation. For worker-backed calls, terminal status follows execution cleanup. The Console inspects these records within existing Thread and Run views. Completion-triggered Runs render as system tool notifications with tool name, status and execution ID, without user attribution or raw envelope JSON.

### External requests

An Agent revision enables `ask_user_question_async` with `async_user_questions: true` and declares application-executed asynchronous tools with `client_tools[].mode: "async"`. Both modes return a retained Tool Execution receipt while the Run continues. Blocking tools and questions keep their resume contract; terminal client-tool output is always blocking.

An external execution begins in `running` with a frozen descriptor for its kind, tool identity and arguments and `awaiting_response: true`. Admission is create-if-absent by execution identity: a retry returns the existing record, including after settlement. A Thread permits up to eight open external executions. They have no worker lease, native Shell or MCP task handle, and do not join worker backlog, recovery, lease expiry or sequential barriers. They survive the originating Run's termination.

A principal with `run` authority on the execution's workspace can settle it through `POST /threads/{thread}/tool-executions/{execution}/respond`. Questions require human authority. Requests carry `{"status":"succeeded","value":…}` validated against the frozen declaration, or `{"status":"failed","error":"…"}` with an error of at most 2,048 characters. Settlement closes the request and stores the immutable result. The same normalized response returns the settled view; a different response or a cancelled execution returns 409. Archived Threads reject responses. Cancelling an open external execution or archiving its Thread immediately closes it as `cancelled` without a completion notice.

Successful and failed responses enqueue one durable release notice in the same transaction as settlement. An active Run receives it as steering input and acknowledges it with a checkpoint. A waiting Run keeps it queued until the explicit resume. For an idle Thread, a response can start a Run even after failure or cancellation; automatic starts inherit the originating authority and compatible model and options. Idle realtime Threads consume background notices when a new realtime Run is opened.

### Durable MCP input

A retained MCP task can checkpoint `input_required` and release its foreground call. Interactive Runs expose pending requests through the originating Run's `/mcp-inputs` resource and through replaceable `interactions` frames in the Session stream. Each request identifies its exact execution, MCP connection and tool call. Scheduled Runs and service-account Runs automatically decline requests; unsupported prompts are also declined.

Human workspace members with `read` can see the pending prompts, including URL destinations. Human members with `run` can respond with `accept`, `decline`, or `cancel`. Only a Form acceptance carries validated content. A response is valid for the prompt the user saw; a changed prompt requires a fresh decision.

Service claims the retained execution in a short transaction, then sends `tasks/update` outside it under the originating Run's authority. Acknowledgement wakes Sweep; a terminal response publishes through the retained-result path. After an explicit rejection, a fresh `tasks/get` can restore a still-pending prompt. When delivery is uncertain, Sweep allows time for the server's state to converge before restoring a still-pending prompt for a fresh decision. Sweep does not replay the submitted content. Responding to an MCP task does not create a successor Run.

## Seal and successor scheduling

Seal changes one thread. Cross-thread delivery goes through the outbox after commit.

| Caller                                  | Authority                                                         |
| --------------------------------------- | ----------------------------------------------------------------- |
| Worker                                  | The full worker predicate                                         |
| Interrupt, archive or a parent's cancel | Thread and run locks; the run is still accepted                   |
| Lease sweep                             | Thread, run and attempt locks; the attempt is current and expired |

A completed or waiting seal commits with the final checkpoint, whose state holds the Harness's deferred requests of a wait, and records the outcome, including the exact pending set of a wait, on the run; if that transaction fails, a later attempt continues from the previous checkpoint. A failed or cancelled seal keeps the last checkpoint as the run's continuation state, except that a terminal failure receipt commits the known tool result with the failure. A worker sealing failed or cancelled may first publish a tail with its unfinished items marked interrupted, and any pages it fills, and move only the tail pointer. Seals by the sweep, interrupt, archive, a parent's cancel or recovery write nothing; readers show any `in_progress` item of a sealed run as `interrupted`.

Inside thread → run → attempt locks, a seal:

1. Records `usage_at_seal` (`requests`, `input_tokens`, `output_tokens` recorded so far).
2. Finishes the attempt, if any: `succeeded` for completed or waiting, otherwise `failed` or `cancelled`.
3. Seals the run's status, output or pending set, and failure; clears `current_run_id`; sets `last_run_id`.
4. Returns still-assigned entries to pending (completed, waiting; `withdrawn` when the thread is archived) or fails them with `run_ended` (failed, cancelled). Consumed entries stay consumed; they record committed incorporation, not successful work.
5. For a child thread's completed, failed or cancelled run, enqueues one `child_result` outbox row keyed by the run ([child runs](#child-runs)). A waiting child run reports nothing.
6. Stages `run.{status}` and `run_attempt.{succeeded | failed | cancelled}` webhooks.

The seal transaction stages durable reclamation of objects outside the run's final keep set ([07](07-facts-and-delivery.md#objects)). After commit, its transaction owner calls `accept` in a separate transaction for a completed or waiting run, without waiting for deletion; failed and cancelled runs pause the thread. The `advance_threads` sweep ([09](09-runtime.md#sweeps)) recovers a lost call: it discovers distinct threads from pending inbox entries and visits eligible threads in rotating ID order, in batches of `control.sweep_batch`. Active, archived, paused and waiting threads are excluded before the batch limit so they do not delay eligible threads; acceptance rechecks eligibility under the thread lock. Discovery work depends on the pending backlog rather than the population of historical idle threads, and a large pending backlog can make a pass more expensive. A thread that fails to advance is logged and retried by a later pass.

**Recovery.** A transient worker failure, a lost lease and a handoff return the run to accepted instead of sealing it, with these exceptions: a cancellation request seals it cancelled, and a failed attempt that was the run's last (`attempts = max_attempts`) seals it failed with that attempt's failure. Otherwise the attempt closes as `yielded` or `failed`, assignments stay, and the run becomes due immediately (handoff) or after min(60, 2^(attempts − 1)) seconds. `run.accepted` and `run_attempt.{yielded | failed}` webhooks are staged, and a run that is due at once wakes workers.

## Waiting, cancel and fork

**Waits.** A run waits when the Harness suspends on deferred calls. `pending` has two required arrays: `approvals` authorizes or denies server-side execution, and `calls` receives externally supplied results. Client-side tools, built-in questions and custom human-operated tools all belong in `calls`. Each call has `tool_call_id`, `tool_name`, `arguments` and optional `presentation`. The combined batch contains one to 128 calls with unique IDs across both categories. `wait_reason` summarizes category presence: approvals alone is `approval`, calls alone is `call`, both is `multiple`. It does not identify whether a human or application supplies the result. Matching model tool items settle as `waiting`, with `ended_at` null. The successor displays the answer without rewriting the parent Run’s items.

Computer takeover leaves the Run lifecycle unchanged. Only blocked Computer callers receive a typed inbox handback notice under the [Computer-only control contract](06a-environment-management.md#handback-and-fresh-observation). It neither supplies deferred results nor changes the full-batch resume requirement.

**Presentation.** Complete Harness requests, including each model call, target call, stable target identity and metadata, remain in the checkpoint. Public `pending` uses the target call ID, name and arguments; resume answers are keyed by that ID. Forwarded approvals for the built-in platform MCP source display the original operation name; approvals for other grouped tools display their canonical grouped name. Harness writes the result back to the associated model call. The public pending/resume schema is unchanged. Pending records use the [Harness deferred format transition](../a13n-harness/07-tool-execution.md#approval-and-deferred-calls); older native pending arrays are not silently converted. Pending approvals retain the existing approval presentation; pending calls have no presentation. Other metadata is never copied to public pending. Built-in question rendering and validation use the actual tool name and arguments; other calls display their tool names and arguments and use the generic call-result path.

**Replies to questions.** A question response names the exact waiting Run and `tool_call_id` through resume. A returned `ask_user_question` value follows the Harness `UserQuestionAnswers` contract: `answers` maps question text to a selection or selections, and optional `response` supplies a general free-text answer. The Service uses the Harness validator against that call's exact arguments before creating a successor. Malformed question values are `invalid_argument` with `field: calls`, `reason: invalid_question_response` and the call ID as `id`. Intentional skipping is an explicit failed call result with a message explaining that no response was given.

**Application ownership.** Applications own answer collection, draft persistence, edits, reviewer coordination and when to submit a complete batch. Service exposes pending items and validates explicit resume requests; it does not save partial answers or automatically resume when an application finishes collecting them.

**Resume** (`POST …/runs/{run}/resume`) resolves the exact wait of the thread's idle waiting run. It needs `run`, an open thread and an `Idempotency-Key`. If the run is not the thread's last run or the thread has a current run, it is `conflict` (`not_idle_waiting_head`) and nothing is stored. The waiting run, not a tool-call ID, identifies the suspension, so a result for a superseded wait conflicts.

The request has two required maps keyed by nonblank `tool_call_id` (at most 1024 characters):

- `approvals`: `{action: approve}` or `{action: deny, reason?: string}`; denial reasons are bounded to 4096 characters.
- `calls`: `{status: returned, value: JSON}` or `{status: failed, message: string}`; failure messages are nonblank and at most 4096 characters. A returned business object containing an error is still a successful tool return; `failed` supplies a native `ToolFailed`, which the Agent handles without necessarily failing the Run.

Both maps together contain at most 128 results. The entire resume, including optional `input`, is at most 262144 bytes of canonical JSON. Their ID sets must exactly cover the corresponding pending categories. Missing, unknown or category-mismatched IDs reject the whole request as `invalid_argument`, with `reason: pending_coverage_mismatch`, `field: approvals | calls`, and `missing` and `unexpected` ID lists. A call ID cannot occur in both maps. There are no omission defaults or partial submissions. Invalid input changes neither the waiting Run nor its Thread and creates no successor.

Only a waiting checkpoint with alias-based Environment paths can authorize resume or a fork. An earlier wait remains readable; a new continuation conflicts with `environment_path_format_changed` before creating a successor. [Checkpoint formats](07-facts-and-delivery.md) govern takeover and cutover.

The validated batch, with normalized question values, is stored as the successor's `resume` without a duplicate inbox entry. The successor has `trigger = resume`, `continue` lineage, and inherits the waiting run's revision, options, principal and authority; `resumed_by_id` records the caller. Replay is keyed by (workspace, caller, key) and compares a digest of the run ID and request. A concurrent replay of the same request key returns the same successor; a different concurrent resume conflicts. A successor that fails is the thread's history like any sealed run, so the wait cannot be resumed again; the next message continues the successor, and calls still without a result end interrupted. Results are never replayed automatically. Attempt recovery retains accepted results and incorporates only those absent from the checkpoint history; it never replays an old approval grant.

Resume also accepts optional `input`, a normal message payload with the same text, JSON, asset and URL parts. The complete result batch and input are one immutable intent, validated and stored together on the successor, with no inbox entry or source-entry ID. Referenced assets must be usable in the workspace, and must reach the model under the successor's inherited configuration and frozen mounts; any refusal rolls back the whole resume. Materialization uses the successor's inherited principal and normal file/endpoint rules. An unreadable input fails the successor, while transient unavailability retries its attempt; neither silently discards the input nor changes the waiting parent. Display content identifies the successor Run as its source.

Deferred results precede the accompanying user content in the native model request. A pre-effect tool checkpoint may exist before that content is incorporated; recovery retains the frozen input until a model-boundary checkpoint includes it. Subsequent checkpoints record its incorporation, so recovery never appends it twice or replays an old approval grant. The input remains distinct from call results: it cannot fill omitted results, answer a question or authorize a call. Ordinary messages also cannot close a wait. Compatible pending steers may still join the resumed Run through normal incorporation; other queued entries retain their order for later acceptance.

**Terminal receipts.** A `client_tool` [output alternative](04-resources.md#run-output) waits on exactly one `pending.calls` item with `terminal: true` and no approvals. The waiting Run has not completed. A `returned` receipt completes its resume successor with the supplied JSON value, including `null`; a `failed` receipt fails that successor. Neither sends another model request. If the canonical JSON value of a `returned` receipt exceeds `worker.output_bytes`, resume returns `413 payload_too_large` before creating a successor, leaving the same Run resumable with a smaller value. Optional `input` is not accepted on this resume; submit a separate message instead. A fork closes the unanswered call in the copied history and runs its own input without answering the origin's wait.

**Cancel** (`POST …/runs/{run}/cancel`, `run` verb) seals an accepted run cancelled at once and records `cancel_requested_at` on a running one; the worker observes it within `worker.authority_seconds`, cancels in-flight work and seals cancelled, and lease expiry covers a missing worker. Interrupting a cancelled run returns it; a completed, waiting or failed run is `conflict` (`run_{status}`). Cancellation neither undoes effects nor cancels child runs.

**There is no retry operation.** A failed or cancelled run is the thread's history like any sealed run, and automatic advancement pauses after it: the next explicit message continues from its last checkpoint, with its unfinished tool calls ended interrupted. Running the same input again means submitting it again; when the history itself caused the failure, such as a provider rejecting it, a fork from an earlier run starts over. Recovery of a crashed attempt is not retry: it resumes the same run from its last checkpoint within `max_attempts`.

**Fork** (`POST …/runs/{run}/fork`) needs a sealed origin (otherwise `conflict` `run_{status}`) whose checkpoint format the Service reads (otherwise `conflict` `checkpoint_incompatible`). It creates a thread in the origin's session with `origin = fork` and the origin thread's `mcp_headers`, and its first entry, atomically under the request key. The new thread shares the origin thread's desired mounts unless `fresh_environments` is set, plus any `environments` the request names ([06](06-environments.md#mounts)), and copies the origin thread's memory mounts plus any `memories` the request names ([11](11-memory.md#mounts)). Forking a waiting run automatically denies inherited approvals with "No decision was given" and fails inherited calls with "No response was given", then incorporates the new message. This is a fork-specific rule requiring no extra parameter, not a resume omission default. It is derived from the immutable origin requests and recorded in the new branch's checkpoint history; recovery does not duplicate incorporated results. It never grants an approval or resolves the original wait. A failed or cancelled origin forks its last checkpoint, with its unfinished tool calls ended interrupted.

**Archive** (`POST …/threads/{thread}/archive`, `run` verb, thread `If-Match`) is final: there is no unarchive or purge, and every fact is kept. Under the thread lock it sets `archived_at`, withdraws pending entries, removes the desired mounts and stops the current run (an accepted run is sealed cancelled; a running run gets a cancellation request). Archive also requests cancellation of all nonterminal retained tools in the Thread, including tools from older Runs. A running run keeps its frozen mounts until it seals; retained tools keep their own active use until cleanup and terminal publication or owner-loss reconciliation. Archived threads refuse submissions, resume, mount changes and header changes (`conflict` `archived`). Repeating archive returns the thread.

## Child runs

An agent's async subagent edges ([04](04-resources.md)) let a run delegate to a child thread through Harness tools. Spawn proves the parent's lease under thread → run → attempt locks. Steer, cancel and continue prove it under run → attempt locks and then lock the child thread and its run; status reads and waits take no lock. No path locks a parent run while holding a child thread.

**Spawn.** A child is identified by the delegating tool call: `(origin_run_id, origin_tool_call_id)` is unique, so a recovered parent finds the same child instead of starting another. Depth is bounded by `worker.child_depth` (`child_depth_exceeded`) and a run's children by `worker.child_count` (`child_count_exceeded`). The child thread is created in the parent's session with `origin = child`, `subagent` set to the edge name and the parent run's frozen `mcp_headers`. Its environments come from the edge policy, never the child agent's default template: `shared` adopts the parent run's frozen mounts, `dedicated` has its acceptance reserve its primary sandbox from the edge's template, `none` mounts nothing. A later acceptance that finds no `workspace` mount gets one from the same edge ([06](06-environments.md#mounts)). It adopts the parent run's frozen memory mounts ([11](11-memory.md#mounts)). Its first message has delivery `next_run`, the edge's pinned revision and `max_usage.requests` equal to the edge's request limit; it starts through `start_run` with `trigger = spawned` under the parent run's principal and authority.

**Dynamic spawn.** `spawn_subagent(name, instructions, prompt, model?, thinking?, selection?)` starts an async leaf. The name is a display label; duplicates and collisions with named children are allowed. Only an ordinary root execution can spawn dynamically. A retained-snapshot fork remains a leaf at depth zero. Named delegation trees keep their existing semantics.

Execution preparation reads names and task-suitability descriptions for eligible Models from the Run’s Workspace. The spawn tool lists each key, a distinct name when present, and its normalized single-line description (up to 1024 characters), marking the effective default. The explicit default or eligible parent Model applies when the call omits `model`.

One derivation function reads the parent's accepted effective configuration, including Run overrides. It appends task instructions, preserves applicable authored instructions, and uses the common Harness delegation projection with no conversation history by default. `selection` optionally lists toolset keys, connection IDs, workspace Skill IDs, builtin Skill names, client-tool names and plugin instance names. An omitted category inherits; an empty list removes it. Values must be parent subsets. Configurations, pins, tool allowlists, permission rules and reviewer policy cannot expand. Omitted toolsets are explicitly disabled so normalization cannot enable defaults. Discovery groups are restricted to retained sources. Plugins retain exact configurations. The child has text output, synchronous compaction, no named or dynamic delegation, and no default Environment or memory creation.

Dynamic children share the parent's frozen Environment and memory mounts, with fresh attempt adapters, and inherit frozen execution policy, Run configuration, context, Session, principal and authority. Browser inheritance is outside this contract. Named and dynamic creation share lease checks, limits, replay, transaction boundaries and result delivery. Snapshot creation, child Thread, first message and accepted Run commit atomically. Replay by `(origin_run_id, origin_tool_call_id)` returns the first accepted Run before new-admission checks; no request digest is added. Parent completion does not cancel children.

**Retained definition.** `Thread.agent_snapshot` is immutable `{definition_id, config}`. The creating child Thread ID supplies `definition_id`; a retained-snapshot fork copies it unchanged. It is a value identity, not a foreign key to an Agent revision. No Agent, temporary revision or separate definition resource is created. Snapshot retention follows the Thread and its history.

Message Inbox entries and Runs retain non-null `agent_id` for source attribution. Every snapshot Run has null `agent_revision_id` and `revision_selection="snapshot"`; ordinary accepted Runs have real non-null revisions. Thus `(revision_selection = 'snapshot') = (agent_revision_id IS NULL)` holds for accepted Runs. It does not apply to Inbox entries, where null still means the ordinary default revision unless the owning Thread holds a snapshot. Snapshot admission requires matching source attribution, null revision and no Agent overrides. It cannot replace the source within that Thread. The shared resolver distinguishes `revision` from `thread_snapshot` using the Thread and accepted record; it never calls revision selection for a snapshot. Worker recovery and views use the same source. Bindings and MCP App references use definition identity, not a fabricated revision.

Every first, successor and retained-snapshot-fork Run uses `revision_selection="snapshot"`. This value does not cause execution policy to be recomposed from live defaults. Snapshot continuations keep the frozen execution policy, Run configuration and request limit. Omitted options inherit; explicit unequal configuration or request limits fail with `run_configuration_immutable` or `usage_limit_immutable`. Business context follows the independent latest-Thread [request context](#request-context) lifecycle. Execution choices may restate frozen leaves, but changes fail with `execution_policy_immutable`. The same validation applies before appending a message or steer and when a queued message is accepted. A fork with the same source `agent_id` and no revision retains the snapshot and its identity; it rejects `fresh_environments=true`. An explicit published revision on a fork uses ordinary revision execution. A fork has no authority over its origin parent's children.

**Source archival.** Each new snapshot Run acceptance checks that retained `agent_id` exists in the same Workspace and its head is not archived, without selecting a revision. Archival refuses new spawn, explicit continuation, deferred-input resume and other new successors with `disabled`. Already accepted Runs, including queued ones and worker retries or handoff of the same Run, continue with normal authority/resource rechecks. Archive does not cancel them. Existing accepted-spawn replay, queries, cancellation and result delivery retain ordinary authorization. Unarchive permits a new continuation of the same snapshot.

Client tools use the ordinary child Run waiting, native resume and terminal-result path. Dynamic children inherit the parent Run's `max_usage.requests`, including an absent limit; snapshot continuations retain it. This is a per-Run request cap, not a shared task-tree quota. Usage belongs to each child Run once and retains source-Agent attribution and the existing admission policy's root allowance. Snapshot role, actual model/thinking, task and source Agent remain inspectable without displaying a fake published version.

**Other operations.** Named admission resolves the current roster; an unknown named edge is `not_found`. Controls reach only child Threads owned by the calling parent Thread, including retained dynamic children. An ordinary async parent retains control tools when creation is disabled. Only exposed delegation/control tools reserve client-tool names. Admission also checks retained-child control names before appending messages and when accepting queued messages; disabling creation does not make those names available in a Thread with children. Refusals follow the [Service tools](#execute) rule. The operations:

- Status reads and waits page (`execution_offset`, `execution_limit`, `total`, `next_offset`) through the runs of every child thread of the parent thread, in spawn order. A wait lasts 30 seconds by default and at most 300, polls only its page's statuses, and returns early when the parent must stop or its worker drains.
- Steer appends a `steer` message while the execution is its child thread's current run, and cancel stops an accepted or running execution like interrupt; otherwise either answers `accepted: false`.
- Continue needs the execution to be its child thread's last run with no current run (otherwise `conflict` `execution_not_resumable`); it appends a `next_run` message and starts the child thread's next run.
- Steers and continuations carry the child run's own agent, revision and frozen options.

**Intermediate messages.** An asynchronous child Run can call `send_parent_message(message)` to append non-blank UTF-8 text to its immediate parent Thread's inbox. The Service proves the sender's current execution authority and derives the recipient from the child's delegation. The message must fit both the 16 KiB text cap and the worker's steering byte budget, including its stored envelope. A full inbox refuses the send without queuing a retry. The receipt identifies the stored entry, sender and parent; it does not mean the parent has read the message or replied. Replaying the same tool call and text returns the same receipt; reusing the call ID with changed text conflicts. The tool is not installed where an existing client tool owns that name.

Messages are distinct `child_message` inbox entries and follow existing inbox order and steering. An active parent can receive one through ordinary steering, a normally completed parent may start an eligible successor, and a paused or waiting parent does not resume merely because a child sent a message. An archived parent rejects new messages. A message identifies the child as its author and cannot satisfy a deferred tool or human-input wait or seal the child Run. The parent can respond through existing child steering.

**Results.** Each completed, failed or cancelled child run enqueues one `child_result` outbox row. Delivery ([07](07-facts-and-delivery.md#outbox)) locks only the parent thread, settles the row and appends a unique entry `{child_run_id, subagent, status, output, failure}` with delivery `steer` and the origin run's principal and authority, then calls `accept` after commit. A result for an archived parent is settled delivered and ignored. A result that does not fit the parent's inbox is deferred without using an outbox attempt ([07](07-facts-and-delivery.md#outbox)), so it is never dropped for lack of room. The result is a notification of that run, not a second completion of the delegating tool call.

A result steers into its origin run while that run is active. Once the origin is sealed, whatever its outcome, the result steers into a later run or is an ordinary queued source: the origin committed the delegating call before the child existed, so the call is in the history the thread continues. The child thread stays directly inspectable in all cases.

## Reads

All reads need `read` on the workspace.

- **Sessions** default to most recently updated first: a business run's acceptance updates its session without changing the session's `version`, and a label edit updates it and changes its `version`. They are filtered by `q` (a session or thread ID, at most 72 characters), `agent_id`, `status` (at most 6) and `trigger` (at most 5) of the latest run, `updated_after`/`updated_before` and `label` (at most 8), all query parameters with `limit` and `cursor` ([10](10-api.md#collections)). The `sort` parameter accepts `updated_at` (default), `runs` or `cost`, with `direction=asc|desc` (default `desc`). Sorting applies before pagination; numeric sorts break ties by Session ID, leave unknown cost last in either direction, and bind cursors to the ordering and filters. Each carries `run_count`, recorded model `cost` (a decimal known subtotal, null when nothing was priced), `unpriced_requests`, and a `preview` of the latest run: its ID, thread, agent ID and name, status, trigger, the first 256 characters of its input text and the first 512 of its text output. `POST …/sessions` creates an empty session (`run`) and `PATCH` changes its labels (`run`, `If-Match`). Both accept optional [Space selection and participation](11-memory.md#session-selection-and-run-views) under `run`. The view includes `memory` and `purpose`. Ordinary lists exclude dedicated organization Sessions. Space organization runs belong to those separate Sessions, leaving business previews, activity ordering and `run_count` unchanged.

- **Message authors** (`GET …/sessions/{session}/message-authors`) resolve 1–100 repeated `entry_id` query parameters against message entries in that Session. The response is `{items: [...]}` with one item per matching entry: `entry_id`, `principal_id`, original `submitted_at`, and the current `PrincipalSummary` (`principal`, null if unavailable). Missing IDs, other Sessions’ entries and non-message entries are omitted. The named Session must belong to the selected Workspace. Workspace `read` permits this limited disclosure of contributor names, emails, kinds, status and avatars; it does not grant access to the member directory or arbitrary Principal lookup. Assignment, consumption, queuing and fork history do not change an entry’s author or submission time. Profiles reflect current values, including disabled accounts, rather than historical snapshots.

- **Threads** expose `purpose` (`conversation` by default, or `memory_organization` for fresh maintenance threads). Ordinary lists exclude maintenance and list oldest first, filtered by `session_id` and `label`. Maintenance stays directly readable and is listed through its Space's organization history. `PATCH` changes labels and `mcp_headers` (`run`, `If-Match`); headers apply to runs accepted afterwards. `origin` (up to three repeated values) and `origin_run_id` filter ordinary Thread reads before pagination, including bounded delegation lookups without navigation numbering.

- **Session Thread navigation** (`GET …/sessions/{session}/threads`) returns bounded, oldest-first `ThreadNavigation` pages under the same Workspace read permission. The Session must exist in that Workspace. Each item carries identity, origin, subagent name and creation time, plus `origin_number` and `origin_count` among all conversation Threads of the same origin in the Session. Its `origin_thread` is a lightweight parent reference with the same name-position fields. Numbering precedes filtering and pagination. Repeated `origin` (up to three) and `thread_id` (up to 100) narrow the result. Cursors bind Workspace, Session and all filters. Execution settings, headers, labels and message history are absent; selected Thread details remain at their resource route.

- **Inbox entries** list in position order, optionally filtered by status; a single entry shows its disposition.

- **Runs** of a thread list newest first. Run collections (workspace search, thread history, lineage and Space organization history) share bounded `RunListItem` metadata: identity, status, trigger, parent/source IDs, charged attempts, timestamps, version and `input_preview: {text, truncated}`. Thread history adds the navigation number and usage aggregates described below. The preview joins text parts in content order, separated by newlines, from the source inbox entry or resume input, and retains at most 200 Unicode code points. Internal results and non-text parts contribute no preview text. Lists do not include full input, output, options, pending calls, mounts, labels or usage records. PostgreSQL projects the required columns and preview prefix; listing never reads object storage. Full values remain available from `GET …/runs/{run}`. The three execution discovery collections stop at whole-record boundaries within the [response budget](10-api.md#bounded-read-representations), so a page may contain fewer records than `limit`.

- **Thread run positioning** accepts an optional `anchor` Run ID, mutually exclusive with `cursor`, to start at that Run without reading intervening pages. The anchor must belong to the authorized Thread. Every page returns `total`, `next_cursor` toward older Runs and `previous_cursor` toward newer Runs. Items remain newest first in either direction. Cursors use `(created_at, id)` positions bound to Workspace and Thread. Counts come from the scoped collection, never the loaded page length. Each new Run has a `created_at` strictly later than the preceding Run in its Thread, so appending a Run preserves existing numbers even when submission transactions start out of order. `PATCH` changes a Run's labels (`run`, `If-Match`), sealed Runs included.

- **Thread run ranking** uses the same endpoint with `sort=cost|calls|duration` and `direction=asc|desc` (default `desc`), mutually exclusive with `anchor`. Sorting applies to the entire authorized Thread before taking a bounded metadata page; `next_cursor` continues the ranking, `previous_cursor` is null. Cursors are bound to Thread, Workspace, metric and direction. Unknown cost or duration is last in both directions; ties use `(created_at, id)` ascending. Every Thread list item requires its chronological `number`, recorded model-cost subtotal (`cost`, null without priced contributions), `model_calls` and `unpriced_requests`; all four fields are present even without recorded usage. A collection item with no recorded usage has null cost; analytics summaries instead use zero for an empty population. Counts include recorded model requests; duration uses sealed minus started time, excluding waiting and unstarted/unsealed Runs. Normal chronological pages use bidirectional cursors.

- **Items** (`GET …/runs/{run}/items`) returns committed display items in ordinal order ([07](07-facts-and-delivery.md#checkpoints-and-display)): by default the newest `limit` (default 200, at most 500) and always the whole tail, whose items live output can still change; with `before`, at most `limit` items just before that ordinal, and with `after`, at most `limit` just after it. `before` and `after` exclude each other. `complete` means the run is sealed, not that all history was loaded; a sealed run's unfinished items read interrupted. Live output continues from the [session stream](07-facts-and-delivery.md#the-session-stream), or from the [thread stream](07-facts-and-delivery.md#the-thread-stream) with no position, not from an items read. One short session reads the tail pointer and the catalogued pages the window needs. Windows entirely before the tail load only immutable pages; a needed tail object gone before it is read is re-read once, then `unavailable`. Pages never change.

- **Screenshots** (`GET …/runs/{run}/images/{image}`) returns retained PNG/JPEG bytes under workspace `read`, with `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Only image references in that Run's committed tail or pages resolve. Uncommitted, private, unknown or other-Run references are `not_found`; storage failures are `unavailable`. Authorization and reference lookup finish before object I/O. This binary media endpoint is not an MCP query.

- **Display content** (`GET …/runs/{run}/contents/{content}`) returns `{id, media_type, value, truncated}` for one [saved display value](07-facts-and-delivery.md#display-values), with `Cache-Control: no-store`. The reference must belong to the Run's committed tail or pages. Unknown, superseded, private or other-run references are `not_found`; missing or damaged objects are `unavailable`. Authorization and reference lookup finish before object I/O. The default detailed read returns the entire saved value.

- **Agent** (`GET …/runs/{run}/agent`) returns `{revision, config}`: the agent revision the run froze at acceptance and its configuration with the run's frozen override applied, as each attempt resolves it. Models, connections and templates the configuration names stay live ([04](04-resources.md)), and the run's frozen mounts stay on the run view.

- **Lineage** returns the run and its ancestors through `parent_run_id`, nearest first across fork origins, 50 per page with a `cursor` ([10](10-api.md#collections)).

- **Attempts** returns every attempt of a run, unpaged.

### Compact and partial reads

The [bounded read contract](10-api.md#bounded-read-representations) adds opt-in views to individual Run details and the other reads described here. Run detail summaries retain identity, the Agent's current name, revision selection, status, trigger, parent/source IDs, charged attempts, wait reason, timestamps, version and input/output/usage/failure previews. Run detail selects named sections such as `input`, `output`, `failure`, `pending` or `options`. Workspace Run search combines Agent, status, Session/Thread, principal and creation-time filters with the single collection representation above. Lineage follows parent links across forks through one bounded recursive PostgreSQL query.

Run Agent views distinguish `revision` and `thread_snapshot`, include `definition_id`, and return null `revision` for snapshots. Summaries identify the real revision when present, actual model, enabled toolsets, resource counts, bounded resource IDs and changed top-level configuration paths. `section=original|effective|overrides` returns the requested value as versioned fragments; `part` selects `all` or a declared AgentConfig field for original/effective. Reference lists state when they are shortened. This representation does not change configuration write semantics.

Inbox lists additionally filter `kind=message|child_message|child_result`. Compact entries retain identity, position, disposition, origin and assigned Run/Agent IDs, time and input and failure previews. Single-entry reads select `input`, `options`, or `failure` for fragments. Detailed and compact entries include `blocked_by_run_id`. It names the idle, unarchived Thread’s last Run when its waiting state blocks a pending entry or its failed/cancelled state pauses a pending entry. An eligible external tool response can auto-start a paused Thread and has no blocker. An active Run, archived Thread, or non-pending entry reports null. A single database read captures the entry and its blocker.

Compact or filtered items use strict ordinal windows, starting at `after=0` when no position is supplied. They accept `kind`, `state` and exact `tool_name`; summaries retain item ID/ordinal, state/time, tool identity and text/argument/result previews, with a compact top-level Run. At most `limit` matches are returned, without an extra tail. A filtered read examines a bounded window and returns `next_after` or `next_before`, even for an empty match window. Backward windows keep output in ordinal order and continue before the earliest returned or examined item. `/runs/{run}/items/{item}/content` requires the matching ordinal and a declared `field`; `result` also resolves native `value` and multipart result fields. Referenced values use the same authorized saved-content reader. Stored content supports compact preview or versioned offset/search reads; source truncation is distinct from response shortening.

## Failure semantics

A run's `failure` is `{code, message}`. Model HTTP failures retain the Harness code and include the safe upstream HTTP status in `message`, such as `HTTP 401`; raw upstream bodies and exception payloads are not returned. An environment provider error carries the provider, its error code and any schema reasons, as an instance failure does ([06](06-environments.md#tables)). The codes the Service produces:

| Code                                                                   | Cause                                                                                                                                                       | Retry                                          |
| ---------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| `cancelled`                                                            | Interrupt, archive, a parent's cancel, or a cancellation request observed by the worker or recovery                                                         | None                                           |
| `authority_revoked`                                                    | Attempt planning or the supervisor finds the workspace archived, or the principal or its frozen authority no longer valid                                   | None                                           |
| `usage_limit_exceeded`                                                 | The next model request would exceed `max_usage.requests`                                                                                                    | None                                           |
| `model_call_unknown`                                                   | A model call named no model of the agent graph ([04](04-resources.md#models))                                                                               | None                                           |
| `environment_unavailable`                                              | A frozen mount cannot be used, or an environment provider error that is not transient                                                                       | None                                           |
| `provider_endpoint_denied`                                             | The endpoint policy refuses a declared URL; the message carries its safe validation reason, such as requiring HTTPS                                         | None                                           |
| `payload_too_large`                                                    | Output exceeds `worker.output_bytes`                                                                                                                        | None                                           |
| `lease_expired`                                                        | The last attempt stopped renewing its lease                                                                                                                 | Earlier attempts recover within `max_attempts` |
| `attempt_failed`                                                       | The last attempt failed with an unexpected error or an unavailable dependency                                                                               | Earlier attempts recover within `max_attempts` |
| Harness codes                                                          | The Harness run failed (model, tool, configuration)                                                                                                         | None                                           |
| `checkpoint_incompatible`, other conflict reasons, Service error codes | A deterministic Service error during execution: a conflict fails the run with its reason (such as `checkpoint_incompatible`), any other error with its code | None                                           |
| Admission codes                                                        | The admission policy refused a call ([09](09-runtime.md#extension-points))                                                                                  | None                                           |

A Service failure raised inside a Harness hook, such as the lease proof, Environment source readiness, or a pinned skill's package read during materialization, reaches the worker wrapped in a Harness error that keeps it as the cause, and the worker classifies that cause as if it had been raised directly. Endpoint-policy refusals retain their safe reason through the same wrapping and fail the Run without another attempt. Unexpected exception messages and upstream response bodies are not exposed through this projection. An `unavailable` Service error, such as the object store failing while a skill package is read or a package whose bytes no longer match its digest, and a transient environment provider error are not failures of the run: the attempt fails with `attempt_failed` and a later attempt runs within `max_attempts`. Any other Service error fails the run with that refusal, and a lost lease ends the attempt without sealing the run, which lease expiry recovers. Entry failures are `run_ended` (the assigned run failed or was cancelled) and the refusal's code, or a conflict's reason, at acceptance or delivery.

A selected [client environment](06-environments.md#execution-and-recovery) may be offline at acceptance. Connection loss during a tool call is reported to the model in that tool result. Only a run that observed a client connection failure gets a one-time reconnect notice on a subsequent ordinary root model request. No notice wakes a sealed run or repeats a tool call.

## Lock discipline

Multi-row domain locks follow thread → run → attempt → environments, sorting IDs within a set. Admission locks Browser rows in Browser ID order before Environment locks. Run acceptance freezes the position-ordered catalog before selecting its primary Environment or acquiring new Environment locks. Atomic first-Run admission prelocks an existing primary together with the initial mounts when both are selected. Acceptance takes a PostgreSQL `FOR NO KEY UPDATE` lock on an existing thread. This serializes thread writes and allows a concurrent fork to validate its foreign key to the origin thread. New use share-locks environments, so it waits only for a stop, delete or lifecycle step, which lock them exclusively. The workspace's environment reservation lock serializes reservations and selection of a lost instance's successor, and no transaction that locks an environment exclusively reserves, so new use may reserve before or after locking environments ([06](06-environments.md#mounts)). Resource rows needed for acceptance follow these; resource operations never lock runs or threads. Object I/O happens outside database locks. Claim and renewal take a suffix of the order, never an earlier lock. Child-result delivery and successor acceptance are separate transactions.

## Trade-offs

- **Assignment is durable, offering is not.** A recovered attempt may offer an entry again that an earlier attempt had shown the model but not committed. Replaying that incorporation is accepted; losing or duplicating a committed one is not.
- **No retry.** A failed run's history continues with its unfinished calls interrupted, and a user resubmits input instead of the Service guessing which effects to repeat.
- **Handoffs are free.** A planned drain does not charge `max_attempts`, so a run can be handed off any number of times; each handoff needs a draining worker, which claims nothing more.

## Invariants

- A thread has at most one accepted or running run, and a run has at most one live attempt.
- An entry is consumed at most once, in the same transaction that moves the checkpoint pointer naming the state that contains it.
- Every execution-dependent mutation passes the single worker predicate with fresh database time.
- A sealed run's facts never change; only its labels do.
- A lifecycle change and its webhook outbox rows commit together.
- No database session is held across external I/O.
- A thread continues its last sealed run, whatever its outcome; nothing starts automatically after a failed or cancelled run, and only an explicit submission continues the thread.
- A child run's result enters its parent thread at most once, keyed by the child run.

## Private Thread Objects

Selecting `toolsets.object_store.enabled` composes the Harness [Object Store Capability](../a13n-harness/24-object-store.md) and binds a private catalog for the owning thread. PostgreSQL metadata scopes every object by organization, workspace and thread over the configured immutable object backend. Automatically captured media never creates a workspace Asset. Inline children share the owning thread; independent children and forks acquire their own catalog even when history contains old references.

Every Store operation proves the current attempt or retained tool-call ownership, checks the run's actual organization/workspace/thread and frozen execution authority, and serializes catalog changes on the thread row. No database session, transaction or lock spans blob I/O. Byte reads verify immutable content and recheck execution ownership after external I/O. A failed byte read rechecks authority and catalog availability: concurrent deletion, expiry or eviction returns object unavailability, while a still-available catalog entry retains the backend failure.

Imports first commit pending metadata that owns cleanup of an interrupted blob write. A bounded blob write precedes a fenced publication to temporary retention. Promotion and temporary eviction serialize on the same thread row. Deletion and expiry commit logical unavailability before physical cleanup; failed blob deletion retains retryable metadata. The control sweep reclaims inactive expired entries and interrupted pending imports after their grace period. It also rolls through the dedicated private object prefix in bounded pages and removes keys with no catalog owner, covering backend writes that finish after pending cleanup or cancellation. Its progress cursor is process-local and safely restarts from the prefix beginning. Backend deletion does not define run completion or authorize replay.

The process `object_store` settings default to a temporary idle TTL of 86400 seconds, 32 objects and 67108864 total bytes per thread. Actual reads refresh access; list/info do not. Stored objects are excluded from temporary TTL and quotas and remain until explicit deletion. The existing backend per-object size limit also applies. The worker binds a Store only for selected agents; supplying a reference grants no cross-thread authority.

MCP connection configuration uses the shared [Object Reference Transport](../a13n-harness/24-object-store.md#object-reference-transport) `object_ref_tools` rules by original server tool name, with an empty map by default. `"*"` sets a connection-wide default; exact names and patterns such as `"*_upload"` select individual tools or groups. Harness owns matching for native toolsets and both Hosts. These rules select transport compatibility, not connection permission; the ordinary connection and dispatch checks remain authoritative.
