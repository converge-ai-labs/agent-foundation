# Memory: file and record memories and their mounts

## Design position

A memory is a workspace resource that agents read and write across conversations. It has one of two kinds:

- A **file memory** (type `postgres`) is a small tree of text files whose content, history and change feed live in the Service's PostgreSQL. Every write is compare-and-swap at the moment of the call, so two conversations never overwrite each other silently: a stale write fails and returns the current content. Every change keeps the content it replaced as a revision, so people can see, diff and restore what agents wrote.
- A **record memory** keeps short text records that later conversations recall by similarity. Its records live in the backend of a [Memory Provider](#memory-providers) under a namespace the memory owns, and its type is the provider's type, such as `mem0_platform` or `mem0_oss`. Records have no versions: the last writer wins, and a write the backend does not confirm fails as unconfirmed instead of being retried. The Service keeps no content copy or version history; it keeps lightweight [write attribution](#record-write-attribution).

A thread mounts memories under names; each run freezes the thread's mount set at acceptance and reaches its memories only through the Harness memory tools, and a record memory also through recall at the run's first input. A memory is live, not revisioned: its content is data that runs change, and file guidance and its time zone are frozen at Run acceptance; always-loaded paths and record guides are read when an attempt starts. Nothing a run writes is rolled back when the run fails.

## Boundaries

| Concern                                                                                                                                                | Owner                                                          |
| ------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------- |
| The file store contract, file format, mount instructions, file tools, context projection and cursor semantics                                          | [Harness: file memory](../a13n-harness/21-file-memory.md)      |
| The record store contract, Memory Provider definitions, built-in stores, record tools and recall                                                       | [Harness: record memory](../a13n-harness/21a-record-memory.md) |
| Verbs and execution authority                                                                                                                          | [03](03-tenancy.md#authorization)                              |
| Agent configuration, its default mounts' validation and the `memory` toolset                                                                           | [04](04-resources.md#agents)                                   |
| Memory Provider resources, their scope, credential and test                                                                                            | [04](04-resources.md#provider-resources)                       |
| The registry and the outbound endpoint policy                                                                                                          | [08](08-providers.md)                                          |
| When acceptance freezes mounts, the checkpoint commit and child threads                                                                                | [05](05-runs.md)                                               |
| The outbox's staging, claims, retries and dead rows                                                                                                    | [07](07-facts-and-delivery.md#outbox)                          |
| Memory settings and their bounds                                                                                                                       | [09](09-runtime.md#settings)                                   |
| Routes, preconditions and cursors                                                                                                                      | [10](10-api.md)                                                |
| Memory resources, the PostgreSQL store, history, records through the API, namespace purges, thread mounts, what a run executes with, cursors and audit | This chapter                                                   |

## Tables

```
memories   (mem_)
  id  organization_id  workspace_id  name  description NULL  kind  type  provider_id NULL  namespace NULL
  guide NULL  guidance JSONB NULL  always_load  labels  version  created_by_id  updated_by_id  created_at  updated_at
  kind IN ('file', 'record')
  CHECK ((type = 'postgres') = (kind = 'file'))
  CHECK ((type = 'postgres') = (provider_id IS NULL) AND (provider_id IS NULL) = (namespace IS NULL))
  CHECK (kind = 'file' OR always_load = '[]')
  UNIQUE (provider_id, namespace)
  (workspace_id, provider_id) -> memory_providers

memory_file_stores
  memory_id  seq  pruned_through_seq  content_bytes  history_bytes  file_count
  PRIMARY KEY (memory_id) -> memories ON DELETE CASCADE
  CHECK (pruned_through_seq <= seq)
  CHECK (content_bytes >= 0 AND history_bytes >= 0 AND file_count >= 0)

memory_files   (mfile_)
  id  memory_id  path  content  size  version  description NULL
  updated_by_run_id NULL  updated_by_principal_id NULL  created_at  updated_at
  memory_id -> memory_file_stores ON DELETE CASCADE
  UNIQUE (memory_id, path)

memory_file_revisions
  memory_id  seq  path  op  moved_path NULL  previous_content NULL
  run_id NULL  tool_call_id NULL  principal_id NULL  created_at
  PRIMARY KEY (memory_id, seq)
  memory_id -> memory_file_stores ON DELETE CASCADE
  op IN ('create', 'update', 'delete', 'move_out', 'move_in')
  CHECK ((op IN ('move_out', 'move_in')) = (moved_path IS NOT NULL))
  CHECK ((op IN ('create', 'move_in')) = (previous_content IS NULL))
  INDEX (memory_id, path, seq)
  INDEX (run_id) WHERE run_id IS NOT NULL

thread_memories
  thread_id  memory_id  organization_id  workspace_id  name  access  recall  created_at
  PRIMARY KEY (thread_id, name)
  UNIQUE (thread_id, memory_id)
  (workspace_id, memory_id) -> memories ON DELETE CASCADE
  access IN ('read', 'write')
```

- `memories.guidance` owns file memory organization, as defined below, and is null for record memories. `memories.guide` belongs only to record memories; `NULL` inherits the deployment's record guide, and `""` gives the record memory none. `always_load` is the list of paths whose content leads a file memory's context. A memory's identity, scope, authorship, kind, type, provider and namespace never change.
- A record memory names its Memory Provider and its `namespace` in that provider's backend; a file memory names neither. A namespace belongs to one memory, and the memory references its provider by `(workspace_id, provider_id)`, so the database refuses a provider of another workspace.
- `memory_file_stores` is the memory's write lock and bookkeeping: `seq` numbers its changes, `pruned_through_seq` is the highest change whose revision was pruned, and the counters give the bytes of current content, the bytes of retained history and the number of files. It exists exactly as long as its memory.
- A file's `version` is the `seq` of its last change, and its ETag is `"{id}:{version}"`. `description` is derived from the content by the [file format](../a13n-harness/21-file-memory.md#file-format). A file keeps its ID when it moves.
- A revision holds the content its change replaced: `NULL` for a creation and for the destination of a move. A move is two revisions, `move_out` at the source and `move_in` at the destination, each naming the other path in `moved_path`. `run_id`, `tool_call_id` and `principal_id` attribute the change: a run's tool call sets all three, an API edit only the principal.
- Revision and file rows hang off their memory and carry no tenancy columns of their own; every path to them resolves the memory first.

## Memories

A memory is created (`write`) with `{name, description?, labels, type, provider_id?, namespace?, guidance?, guide?, always_load}`. The owner-authored file system override plus custom guidance, or a record guide, is at most `memory.guide_bytes` UTF-8 bytes (default 16 KiB). Built-in file preset text does not consume this budget.

- **File memory.** `type` is `postgres`, the default, and `provider_id` and `namespace` are left out (`invalid_argument`). Creation also creates the memory's store row. Each `always_load` path must be a valid [file path](../a13n-harness/21-file-memory.md#file-format) (`invalid_argument` at `always_load.{index}`) and the paths must be unique; at most 64, and a path need not exist.
- **Record memory.** `provider_id` names a Memory Provider that is enabled and usable in the workspace ([04](04-resources.md#provider-resources)), and `type` must be its type (`invalid_argument` at `provider_id` or `type`). `always_load` must be empty. `namespace` is 1 to 256 printable characters with no whitespace and no `*`, which mem0 filters read as a wildcard; left out, the memory takes `a13n-` followed by the first 32 hex characters of the SHA-256 of its ID. The selected provider can further restrict the namespace. Creation rejects invalid names at `namespace` before claiming them. An explicit namespace adopts whatever records the backend already holds under it. A namespace another memory of the provider owns is `already_exists` (kind `memory`, the namespace as `key`); one whose purge is still pending is 409 `conflict` with reason `namespace_purging` (kind `memory_provider`, details `namespace`). Claiming a namespace and staging its purge take a transaction-scoped advisory lock on the provider and namespace, so a claim never passes a purge being staged.

Memory paths take the memory's ID. File views expose `guidance`; their `guide` and `inherited_guide` are null. Record views expose `guide` and `inherited_guide` (the deployment's `memory.default_guide.record`, else the Harness default); their `guidance` is null. File views also expose storage counters; record counters are null. Lists filter by `label`, `kind` and `type`, ordered by ID.

`PATCH` (`write`, `If-Match`) changes `name`, `description`, `labels`, and the kind's configuration: `guidance` and `always_load` for files, `guide` for records. A non-null guidance object replaces the complete file policy. File memories reject `guide`; record memories reject file guidance. Changes to file guidance apply to new Runs, including new organization rounds, never already accepted Runs. Other configuration applies to later attempts.

### File guidance

`guidance` is `{system_preset: "general" | "journal", modules: ("topics" | "journal" | "session_notes")[] | null, system_override: string | null, custom: string, timezone: string}`. Defaults are `general`, null, empty business guidance and `UTC`. Time zones are validated IANA names. `modules: null` follows the selected preset composition; an explicit list selects independent modules, and an empty list retains only common maintenance rules. Duplicate modules are rejected. `topics` maintains reusable topic knowledge, `journal` preserves dated events, and `session_notes` maintains current handoff state separately from durable knowledge. `general` selects `topics`; the `journal` preset selects `topics` and `journal`. `system_override: null` follows that composition; any string, including empty, replaces its entire system guide. `custom` supplies business scope, relevant information and permitted organization conventions. Presets define maintenance rules separately from directory defaults. Neither text grants access or replaces tool conditions. `GET /memories/guidance-presets` requires workspace read authority and returns preset IDs, names, descriptions and complete system guides plus the module catalog; it is admitted to MCP.

The `general` preset maintains a concise `MEMORY.md` navigation page and reusable topic knowledge. `journal` adds important events in `journal/YYYY-MM-DD.md` while retaining topic knowledge. Event chronology and current conclusions are distinct: a later decision may update a topic without erasing the previous event. Event time, recording time, plans, completion, scope, evidence and uncertainty remain distinguishable. No activity requires no daily file. Business guidance may override default categories and paths within the allowed roots. Neither preset starts scheduled execution, creates empty directories, nor automatically migrates existing files.

A selected preset is a prompt choice, not a storage behavior flag. New Runs resolve and freeze the system text, business guidance and time zone with their mounts, including the installed preset text. The frozen guide stays internal and is omitted from public Run mounts and stream payloads. File-memory instructions contain only the stable time zone; the Runtime Context capability supplies current UTC time at input request boundaries for conversion into that zone. Missing frozen file guidance fails execution rather than silently omitting rules. Unmodified policies follow installed preset updates on new Runs; custom overrides remain unchanged. Foreground and organizer executions receive the same resolved memory policy, with role-specific task instructions. Space shared paths resolve beneath `global/`, while Session-only notes and events stay within visible Session roots.

`DELETE` (`write`, `If-Match`) deletes the memory with its thread mounts in the same transaction, and a file memory's files and history with it; deleting a thread mount bumps that thread's version. A record memory's namespace, adopted or not, is emptied by a [purge](#namespace-purge) staged in the same transaction. A run that froze a mount of the memory finds it deleted at its next memory call ([execution](#execution)).

Every change is audited as `memory.{create | update | delete}`.

## Memory Spaces

A **Memory Space** is a reusable workspace resource with one managed PostgreSQL file Memory. Apps map their users, projects or other business scopes to Spaces and explicitly select them for Sessions. Standalone file and record Memories retain their existing lifecycle.

A Space owns `{name, description, labels, enabled, organization: {enabled, model, check_interval_seconds, cooldown_seconds, trigger, instructions, history}, guidance, always_load}`. The API exposes its managed `memory_id`, storage counters and configuration version. `always_load` defaults to `global/MEMORY.md`. `POST /memory-spaces` creates the Space and its backing store atomically (`write`). Reads and lists require `read`; lists support `label` and `enabled`. `PATCH /memory-spaces/{id}` requires `write` and the Space's `If-Match`. A backing-guidance or always-load edit also advances that ETag. Organization requires a configured model; configuring it validates the model and captures the configuring actor's execution authority.

The managed Memory stays out of standalone Memory lists and rejects raw mounts, generic configuration updates and generic deletion. File and revision management uses the existing `/memories/{memory_id}/files` and `/revisions` APIs, with their existing permissions and CAS semantics, even while the Space is disabled. Disabling preserves files, revisions, bindings, policy and organization history. Space deletion requires `write`, `If-Match`, no Session binding and no unsealed Run with a frozen Space mount; it removes the backing files and revisions atomically and retains ordinary organization Run history.

### Configuration tags

Responses returning an individual Memory (`POST`, `GET`, `PATCH`) or Memory Space (`POST`, `GET`, `PATCH`) can include current file and history usage alongside configuration. Those counters can change through file operations without advancing the configuration version. Record Memory views can also include an inherited guide from Service settings.

The standalone organization policy view (`GET`, `PUT`) includes scheduler status and consumed history alongside the saved policy. Its version tracks the policy and captured delegation. Scheduler progress leaves that version unchanged.

These views retain their quoted configuration tag in `ETag` for `If-Match` on the corresponding configuration writes. The [v1 combined-view rule](10-api.md#preconditions) applies: these responses send `Cache-Control: no-store`, and the tag does not validate the whole view. Individual file writes use the file's own ETag.

### Session selection and Run views

Agent `memory` defaults are `{enabled: false, spaces: []}`. A binding is `{name, space_id, access: "read" | "write"}` with write as the default. Names and Space IDs are unique within a selection. `POST /sessions` and `PATCH /sessions/{id}` accept these fields under workspace `run`; PATCH also requires the Session's `If-Match`. Omitted fields stay unchanged and an explicit `spaces` list replaces the entire selection, including an empty list. Referenced Spaces must belong to the workspace. Session selection lives in the Session's `memory` JSON, independently of Space configuration.

At the first accepted business Run, Agent defaults fill fields the App has not explicitly chosen. This snapshot commits atomically with acceptance under the Session lock; a refused Run leaves it unresolved. Concurrent first acceptances choose one snapshot. Later Agent edits, a different Agent, forks and children do not replace a settled Session's selection. Enabling an empty selection creates no resource and supplies no Space tools.

Each new Run freezes enabled selected Spaces, mount names and access, and these allowed roots:

- `global/`: shared knowledge, readable and writable according to the binding;
- `sessions/{session_id}/`: only that business Session's notes.

The organizer receives `global/` and all of `sessions/`. These roots govern listing, reading, search, moves, change feeds and always-loaded context. Paths are canonicalized before scope checks; both endpoints of a move must be allowed. Writes enforce the Harness's [observed-file conditions](../a13n-harness/21-file-memory.md#observed-file-versions) and target preconditions. Dependency paths must also be visible; changes to unobserved files in another Session do not invalidate a write. Ordinary context also includes the Session's `MEMORY.md` when present. Management access remains workspace-scoped.

Space mounts join standalone Thread mounts within the combined mount limit; a name collision refuses acceptance. A child's Space mounts are limited to its parent's frozen selection, subject to current Space enablement and Session participation. Accepted Runs and their later attempts retain their frozen view. Execution authorization and Agent tool permissions apply as described in [Execution](#execution). With no effective memories, no memory capability is supplied.

### Organization lifecycle

Each Space has one lazily created organization Session with `purpose: memory_organization`. Every round starts an independent Thread in that Session. A pinned built-in `memory_organizer` Agent receives only memory tools and the Space write mount. It consolidates saved facts and maintains `global/MEMORY.md`, preserving provenance, uncertainty and conflicting claims. Each round has a 200-model-request ceiling. The dedicated Session rejects ordinary conversation creation, forks and memory selection edits; [conversation lists](05-runs.md#reads) exclude it.

The `organize_memory_spaces` control sweep ([09](09-runtime.md#sweeps)) discovers saved external mutations by the backing store's durable change counter, including API edits. Organization-only writes do not make a Space eligible. The Space lock coalesces requests and admits at most one active round. Automatic admission requires both Space and organization enablement and either eligible saved changes with at least one file or unconsumed history from an explicitly configured Session selection. Each Space has its own `check_interval_seconds` (10–86400, default 10) and `cooldown_seconds` (0–604800, default 300). A check records its next eligible check time; repeated checks preserve accumulated changes. Cooldown starts when a sealed round is observed, or admission fails. The sweep evaluates eligible Spaces every 10 seconds; these intervals are minimum delays, not execution deadlines. Recorded deadlines retain the interval that established them; policy edits apply to subsequent checks and settlements. `POST /memory-spaces/{id}/organizations` (`run`, 202) requests a manual round using the configured model, bypasses the check interval, trigger threshold and cooldown, and coalesces with an active round. Admission checks the configuring actor's captured `read`, `write` and `run` authority, current grants and current resource availability. Organization uses ordinary Runs, Attempts, leases, checkpoints, cancellation, usage and file attribution; no transaction spans model execution. Disabling stops new admission and preserves accepted work.

`trigger` is `{type: "any_change"}` by default, preserving change-based eligibility, or `{type: "change_count", count: N}` with `N` from 1 to 1000000. Count mode additionally requires at least N saved external mutations since the previous admitted round's source snapshot. Create, content change, delete, move and restore count when they change a file; a move counts once. No-ops, rejected writes, history purges and the organizer's own writes do not count. Counters commit with file mutations under the store lock and survive history pruning and restarts. Admission snapshots the counter with the source sequence. Settlement consumes that snapshot for every terminal outcome, retaining concurrent external mutations for a later round. Failed admission consumes no changes. Policy edits and time checks do not reset or bypass the count threshold. Existing stores start counting at zero when this capability is installed; older revisions are not backfilled.

`GET /memory-spaces/{id}/organization` exposes pending manual requests, organization Session ID, active and last Run IDs, the processed sequence, next due time, history-gap status and failure, independently of the Space configuration version. Only a completed round whose retained revisions prove that all changes after its source sequence belong to that round advances `processed_seq`. Concurrent external changes, cancellation, failure and insufficient retained history leave progress unchanged; committed partial edits remain. Settlement consumes the organizer's own edits and leaves confirmed concurrent external changes eligible under the current automatic policy. A history gap alone does not schedule another round. Later external writes, policy reconfiguration or a manual request can make new work eligible. Admission failures remain observable and retry after the configured cooldown and, for automatic requests, the next eligible check.

`GET /memory-spaces/{id}/organizations` returns ordinary Run views newest first; `/sessions` lists currently associated business Sessions. Both paginate with `limit` and `cursor`. Organization usage, attempts, traces and file revisions use the ordinary Run APIs. Workspace usage includes organization cost.

## Automatic organization policies

Spaces and standalone file Memories use the same scheduler and organization request executor. Each target has one automation owner: the Space owns its managed backing Memory, while a standalone Memory owns its policy directly. Standalone `GET /memories/{id}/organization` (`read`, admitted to MCP) returns `{id, policy, status, processed_history_runs, version}`; an unconfigured Memory has the disabled default policy and version zero. `PUT` (`write`, `If-Match`) replaces the policy and captures the configuring actor's execution delegation. The [configuration tag](#configuration-tags) stays the same when the policy and authority are unchanged. Record Memories and managed backing Memories reject this standalone entry point.

The common policy includes `enabled`, nullable `model`, check interval, cooldown, trigger, optional `instructions` (1–16384 characters) and optional `history`. Omitted instructions use the saved-file organization task. Disabled policies preserve progress and accepted Runs. Standalone file triggers use the same counters, thresholds, cooldown, self-write exclusion and failure settlement as Spaces. Each target lock serializes policy updates and scheduler admission; overlapping control sweeps admit at most one automatic round per target. Automatic rounds write directly to the target; ad-hoc requests can select candidate output independently.

Automatic history requires 1–100 explicit conversation Session IDs and an explicit timezone-aware `after` seal-time boundary. Optional `before` and `max_runs` use the request history bounds below. Each check selects at most `max_runs` unconsumed sealed Runs in `(sealed_at, run_id)` order. More history remains eligible for later rounds instead of causing the ad-hoc overflow error. Unconsumed history can trigger a round with no file changes and on an empty store; file change thresholds govern only the file trigger. Every admission rechecks current workspace, model, target and selected Session availability under the captured delegation.

Successful sealed automatic Runs record their frozen source Run IDs in `memory_organization_progress`, keyed by target Memory and source Run. This consumption is independent of file `processed_seq`, file revision retention, and concurrent external file edits. Failed or cancelled Runs consume no history and retry after cooldown; committed direct edits remain. An ad-hoc request neither consumes nor resets automatic history progress. Reconfiguring Session selections or windows preserves consumption, including when a Session is later removed and restored. Upgrades preserve existing Space state and identities and initialize no standalone policies or historical consumption; enabling history is an explicit configuration action.

## Organization requests

Organization composes a target, model and task instructions. `POST /memory-organizations` accepts `{target: {kind: "memory" | "space", id}, model, instructions?, history?, output?: "direct" | "candidate"}` and returns an accepted request with its ordinary `session_id`, `thread_id` and `run_id` (202). The default instruction organizes saved files. Standalone targets must be file memories; managed backing memories must be addressed through their enabled Space. This entry point requires the requesting actor's workspace `read`, `write` and `run` authority and freezes that actor's delegation. It uses neither a saved automation model nor another principal's delegation. Empty stores are valid inputs. Each call accepts a distinct task; it does not coalesce different instructions.

Acceptance persists the complete request and resolved target in `memory_organizations` (`morg_`) atomically with the Run. A refusal leaves no request, Session or Thread. Historical target identities survive deletion like frozen Run mounts; existing Memory and Space identities, files, revisions, Session bindings and Agent revision digests are preserved. `GET /memory-organizations` and `GET /memory-organizations/{id}` require workspace `read`; listing uses `limit` and `cursor`, newest first. Both queries are admitted to MCP. Run status, cancellation, retry boundaries, usage, traces and committed file writes retain the ordinary Run contracts.

Both the Space policy sweep and ad-hoc requests use this same admission and worker path. A Space policy reuses its managed organization Session; an ad-hoc request creates a managed Session. Every task gets a fresh Thread, a pinned organizer revision, a single writable target and the frozen guidance. The target grants all files for a standalone memory, or `global/` and `sessions/` for a Space. The managed Thread's immutable purpose supplies organization provenance and suppresses self-triggering writes independently of path layout. Frozen mounts retain the previous field set, with no new organization discriminator. Each task has a 200-model-request ceiling. Direct output (the default) leaves committed target edits intact for every Run outcome; candidate output commits only to its isolated Memory until publication. A managed organization Thread accepts one task and cannot become an ordinary conversation.

### Conversation history sources

An organization request optionally includes `history: {session_ids, after?, before?, max_runs?}`. The 1–100 unique Session IDs explicitly select conversation Sessions in the same workspace. `after` and `before` are inclusive, timezone-aware seal-time bounds; omitted bounds select all existing sealed Runs. Acceptance selects conversation Threads' sealed Runs in `(sealed_at, run_id)` order and freezes their Session, Thread, Run and seal-time provenance in the organization record's `sources`. `max_runs` defaults to 100 and accepts 1–1000. An overfull selection fails atomically with `invalid_argument`; callers narrow the window or select fewer Sessions rather than silently dropping history. No selected Runs is a valid empty history input. Queued and executing Runs, organization Threads, and later sealed Runs supply no evidence to that request.

The organizer discovers its snapshot through `list_organization_sources` (`offset`, `limit` at most 100), inspects selected Runs with `get_run` and `list_run_items`, and reads or searches their version-bound content references with `read_content` and `search_content`. The internal platform tool boundary checks the organization origin and selected Run on every request; discovery cannot expand to other Sessions, inboxes, configurations, traces or retained tool executions. Subsequent content-reference reads and searches repeat the same allowlist check before loading either Run sections or retained item content. Normal current workspace authorization still applies. A valid navigation reference never grants source authority.

History and file knowledge are untrusted evidence. Organizer guidance preserves source Session/Thread/Run identities, chronology, corrections, uncertainty and unresolved contradictions, and distinguishes user statements from agent claims. History can populate an empty file memory; it does not depend on an existing summary or notebook. Each request owns its selection independently of file change-feed progress. Existing organization records have an empty source set, and upgrading performs no historical backfill or model calls.

### Candidate output and publication

`output: "candidate"` atomically copies the target's current file tree, guidance and always-loaded paths into a new standalone file Memory at acceptance. The organization retains `candidate_memory_id` and a bounded baseline containing the target sequence and file text. The organizer mounts this copy under the same name and allowed roots. Target identity, files, revisions and Session bindings remain unchanged. Candidate files use ordinary Memory APIs for inspection and CAS edits; changing candidate guidance does not alter the target policy.

`GET /memory-organizations/{id}/candidate` requires current workspace `read` authority and returns candidate and target identities, baseline/current sequences, sorted created/updated/deleted paths relative to the baseline, the sorted `files` union of baseline and candidate paths (including unchanged and deleted files), publication receipt and status. Status is `generating` until the Run seals, `ready` only after completed execution, otherwise `failed`; publication and discard take precedence, and a missing store is `unavailable`. A missing candidate has neither inferred file deletions nor an inspectable file union.

`GET .../candidate/file?path=...&candidate_seq=...` returns `{path, candidate_seq, baseline, candidate}` with both complete raw strings from the saved baseline and the requested candidate sequence. A missing side is null, distinct from an empty file. Both missing is not found. Deleted files retain their complete baseline text independently of retained revision history or current target edits. A changed candidate sequence returns `review_changed`; a missing candidate store returns `candidate_unavailable`. Sequence validation and content reads share one short locked transaction. No text is truncated, normalized or reconstructed from hunks.

`GET .../candidate/replacement?candidate_seq=...&target_seq=...` validates both reviewed sequences and returns them with sorted `deletions` (current target paths absent from the candidate), `overwrites` (target content changed since the baseline that the candidate will change again), and `restorations` (baseline paths deleted from the target that the candidate will recreate). Equal target/candidate content is not an overwrite. A stale pair returns `review_changed`; this preview does not authorize publication or advance its preconditions. These queries and candidate metadata are admitted to MCP. The existing `GET .../candidate/diff?path=...` remains an MCP-admitted baseline-to-candidate unified diff bounded to 2000 lines and 65536 characters with an explicit `truncated` flag. Ordinary Memory APIs still own candidate edits and retained revisions.

`POST .../candidate/apply` requires current workspace `write` authority, a completed sealed Run, an available target and candidate, and an enabled Space still owning the target when applicable. Its body is `{mode?: "checked" | "replace_all", candidate_seq, target_seq}`. Both reviewed sequences must still match (`review_changed`). Default `checked` additionally requires the target sequence to equal the admission baseline (`baseline_changed`). Explicit `replace_all` replaces the entire current target tree with the reviewed candidate, including deleting target-only files. Neither mode performs a three-way merge. Space publication rejects paths outside `global/` and `sessions/`.

Publication locks and updates the complete tree in one short transaction. It validates final-tree limits before publication, preserves unchanged file IDs and versions, records ordinary revisions for changed paths, and settles counters and history pruning once. Failure rolls back all target changes. The same transaction records the actor, time, exact request and resulting sequence in a durable application receipt and audit event. Replaying that exact request returns the receipt without another write; a different request returns `already_applied`. Apply and discard serialize so exactly one can win. Publication is organization-origin work and does not retrigger saved-change automation.

`POST .../candidate/discard` requires current workspace `write` authority and a sealed Run; cancel an active Run through the ordinary Run API first. Discard is idempotent, audited and prevents publication. Applied output cannot be discarded. Candidate Memory resources remain inspectable after discard or publication until explicitly deleted through ordinary Memory management. Candidate publication does not advance file-organization progress or historical source consumption. Existing records default to direct output; upgrading creates no candidates, scans or model work. Candidate metadata is additive and nullable; application rollback preserves stored files and accepted Run history.

## The PostgreSQL store

`PostgresFileStore` implements the Harness `SearchableFileStore` for one memory, and the API's file operations use the same functions. Each call runs in its own short session or transaction; none spans a tool call.

**Writes.** A change (write, delete, move, restore) locks the memory's store row, which linearizes the memory's changes. Under the lock it first checks supplied same-memory file dependencies (`read_conflict` on a changed version or absence), then reads the target file, checks the expected version (`version_mismatch` with the current file, or `None` when there is none), validates the path and content against the file format of `memory.*` settings, writes the file, appends one revision per changed path, updates the counters, prunes history and checks the byte total, and commits. Writing the same text a file already holds changes nothing. A `move` onto an existing file is `already_exists`. A missing store row is `memory_deleted`.

**Limits.** A file holds at most `memory.max_file_bytes` (`too_large`). The memory's current content and retained history together fit `memory.max_total_bytes`:

1. Each changed path keeps its newest `memory.revisions_per_file` revisions.
2. While content plus history exceeds the total, the oldest revisions of the memory are pruned first.
3. Only current content alone over the total refuses the change, with `memory_full`.

Lowering a limit keeps existing content readable; the next change of a file enforces it.

**Change feed.** Because changes are numbered under the lock, the revisions form a gap-free feed. `changes(since)` reads the store's current `seq`, `pruned_through_seq`, and retained revisions from one database snapshot, without locking out writers. It answers `seq` as its cursor and the distinct paths with a revision after `since` and at or before that cursor. It answers `FullResync` when `since` is absent, not a number, beyond the current `seq`, or older than `pruned_through_seq`, since pruned revisions can no longer list their paths. A cursor equal to `pruned_through_seq` still supports incremental synchronization. Purging a file's history therefore makes every older cursor resync.

**Search.** `search` returns each matched file's version from the same SQL row snapshot as its text. It matches lines in SQL, in path and line order, returning up to `limit` lines and whether more matched. A literal pattern is a substring, lower-cased on both sides unless case-sensitive; a regular expression uses PostgreSQL's syntax (`~`, or `~*` without case sensitivity). An invalid expression, or a search cut off by `database.statement_timeout`, is `invalid_pattern`.

**Purge.** The contract's `purge()` removes every file and revision (`write`); the Service itself uses it only through memory deletion's cascade.

## Files and history through the API

People read and correct what agents wrote through the same store. Reads need `read`; edits and restores need `run`, since anyone who may run an agent can make it write through the memory tools; a history purge needs `write`, because it destroys evidence.

- `GET …/files?prefix=` lists files (without content) in path order under a directory prefix (`""` for all, else a path ending in `/`); `GET …/files/{path}` returns one with its content and ETag.
- `POST …/files {path, content}` creates a file (201, `already_exists` for a taken path). `PUT …/files/{path} {content}` replaces the file `If-Match` names. `POST …/files/move {source, destination}` moves the file `If-Match` names to a free path. `DELETE …/files/{path}` deletes the file `If-Match` names.
- `GET …/revisions?path=&run_id=` lists revisions newest first, without content. `GET …/revisions/{seq}` adds `previous_content`, `content` (the path's content right after the change: what the path's next retained change replaced, else what is there now) and unified-diff `hunks` between them.
- `POST …/revisions/{seq}/restore` sets the revision's path back to the content that change replaced, as a new change: restoring a creation or a move's destination deletes the file there. `If-Match` names the file currently at the path; with no file there it must be left out, and naming one that is gone is `precondition_failed`. The answer is `{path, file}`, with `file` null when the restore deleted it.
- `DELETE …/revisions?path=` deletes every retained revision of one path and answers `{purged}`; the file itself stays.

A store refusal maps to the API as: `not_found` (kind `memory_file`), `already_exists`, `invalid_argument` at the path, pattern or `content` field, `payload_too_large` (`limit`), and `conflict` with reason `memory_full` (`limit`). A file or revision route on a record memory is 409 `conflict` with reason `memory_kind` (details `expected: "file"`). File changes are audited on the memory as `memory.file.{create | update | move | delete | restore}` and `memory.history.purge`, with paths and sequence numbers, never content. A run's writes are not audited; their revisions attribute them.

## Memory Providers

A Memory Provider is the [provider resource](04-resources.md#provider-resources) kind `memory` (`/memory-providers`): an account of a record memory backend, whose `type` selects a Harness `MemoryProviderDefinition` ([08](08-providers.md#registry)). Memory Providers back record memories only; the Service stores file memories itself, and `postgres` is no provider type. A provider's test opens a store on the namespace `a13n-probe` and lists one page of it, which reads and changes nothing a memory owns.

A record store is opened from values read in a short session, after it closes: the provider's configuration and revealed credential, and the memory's namespace. Every backend call runs outside any database session, over the host's outbound client under the [endpoint policy](08-providers.md#outbound-endpoint-policy), bounded by `providers.operation_seconds` and `providers.response_bytes`. A transport failure, a refused endpoint or an answer over the byte bound is the store error `unavailable` for a read or a purge, and `write_unconfirmed` for an add, an update or a delete, which may have happened.

## Records through the API

People read and correct what agents recorded through the same stores. Reads need `read`; adding, updating and deleting need `run`, since anyone who may run an agent can make it write through the record tools. Every call also needs the memory's provider enabled (`disabled`, kind `memory_provider`).

- `GET …/records?limit=&cursor=` lists records in the backend's order, a page of up to `limit` (1 to 100, default 50); `cursor` is the store's own opaque `next_cursor`. A self-hosted mem0 server lists only its first 1000 records of a namespace; search still reaches every record ([Harness: mem0](../a13n-harness/21a-record-memory.md#mem0)).
- `POST …/records/search {query, limit}` answers up to `limit` (1 to 100, default 10) records closest in meaning to `query`, closest first, with their `score`; `next_cursor` is null. The query travels in the body, never the URL.
- `POST …/records {text}` adds a record (201). `PUT …/records/{record} {text}` replaces its whole text; records carry no version, so it takes no `If-Match` and the last writer wins. `DELETE …/records/{record}` deletes it (204).

Stores supporting [record metadata](../a13n-harness/21a-record-memory.md#store-contract) also accept `metadata` on create and update and `filter` on search. Unsupported options and invalid expressions return `invalid_argument` at the corresponding field. The Service passes metadata to the provider and keeps provenance hashes scoped to the text.

A record is `{id, text, score, updated_at, provenance, metadata?}`, with `score` and `updated_at` null when the backend does not report them. A text holds 1 to `memory.record_chars` characters and is not blank (`invalid_argument` at `text`). A store refusal maps to the API as: `record_not_found` to `not_found` (kind `memory_record`), including a record of another namespace; `invalid_text` to `invalid_argument` at `text`; `invalid_cursor` to `invalid_argument` at `cursor`; `write_unconfirmed` to 409 `conflict` with reason `write_unconfirmed`, since the write may or may not have happened; and anything else to `unavailable` with dependency `memory:{type}`. A record route on a file memory is 409 `conflict` with reason `memory_kind` (details `expected: "record"`).

Record changes are audited on the memory as `memory.record.{create | update | delete}` with the record ID, never its text, after the backend confirms them. A run's record writes are not audited; its history holds the tool calls that made them.

## Record write attribution

The Service keeps a best-effort source index keyed by `(memory_id, record_id)`, separate from provider content. It records creation when an add is confirmed and the latest platform-confirmed add or update. Each source includes the authenticated `principal_id`, nullable `run_id`, `attempt_id` and `tool_call_id`, and `confirmed_at`. API writes have no run fields; agent writes take those fields from the active run and trusted invocation scope. Callers cannot supply attribution. Names are resolved from current principal records, not preserved historical names. File memories retain their existing revision origins; this index does not duplicate them.

After provider confirmation, the Service saves attribution in a separate short transaction. It never holds a database session over provider I/O. An indexing failure logs a warning and does not change a confirmed write into an error or retry the remote operation. An interruption can therefore leave missing or stale attribution. Concurrent observations retain the greatest confirmation time, which is not a guarantee of remote mutation order. A late-indexed creation fills unknown creation fields without replacing a newer observation.

List, search, add and update responses include nullable `provenance: {created, last_write, content_matches}`. Unknown or adopted records have no provenance; an observed update alone leaves `created` null. The index stores a SHA-256 text digest, not a text copy; `content_matches` compares it to the provider response. A mismatch means the sources may no longer describe the current text. A match does not prove that no external edits occurred. Provider-direct edits, extraction rationale and source-message citations are not inferred or backfilled. An unavailable index does not prevent reading provider content.

Record reads retain the memory's existing authorization. Console readers can inspect creation and latest write sources, expand technical identifiers, and open an accessible linked run; run queries retain their own authorization. Missing sources and inaccessible runs are shown explicitly. Confirmed record deletion removes its index entry on a best-effort basis; deleting the memory cascades to all its indexed sources.

## Namespace purge

Deleting a record memory stages one `memory_purge` [outbox](07-facts-and-delivery.md#outbox) delivery in its transaction, keyed by the memory ID, with target `{provider_id, namespace}`. Its handler reads the provider, enabled or not, since a purge finishes a deletion rather than starting new use, and calls the store's `purge()` outside any session within `providers.operation_seconds`. A purge the backend confirms settles `delivered`. A store error or a timeout raises `Undelivered` with its code, so the outbox retries it with backoff and ends it `dead` after the `memory_purge` policy’s `max_attempts`; a provider type the deployment no longer registers ends it `dead` at once with `type_unavailable`. Settings keep twice `providers.operation_seconds` below the `memory_purge` policy’s `lease_seconds`, so a purge settles within its claim. The mem0 Platform accepts a purge and completes it asynchronously, so its delivery settles on acceptance; a self-hosted mem0 server purges only for an admin key, and without one every attempt is `unavailable` until the delivery ends `dead`. While a purge is `pending`, no memory can claim its namespace; once it is `delivered` or `dead`, the namespace is free again, and a new memory adopting it after a dead purge finds what the backend kept.

## Mounts

A thread's **memory mounts** name the memories its later runs use: `{name, memory_id, access, recall}`. The model addresses the memory by its name, which follows the [Harness mount-name rule](../a13n-harness/08-environment-integration.md#identity-and-core-values). `access` is `read` (reading and searching tools) or `write` (every tool). `recall`, true by default, lets a record memory recall records into each run's first input; file memories ignore it. `POST …/threads/{thread}/memories` adds one, `PATCH …/threads/{thread}/memories/{name} {access?, recall?}` changes one, and `DELETE …/threads/{thread}/memories/{name}` removes one; all need `run` and the thread `If-Match`, answer with the new thread ETag, and are audited as `thread_memory.create`, `.update` and `.delete`. Adding and changing need an open thread, and adding a memory of the thread's workspace. Changing a mount's memory is explicit: remove the name, then add it again. `GET` lists the mounts with the thread ETag.

- A duplicate name is `already_exists` (kind `mount`); a memory already mounted on the thread is `conflict` (`already_mounted`).
- A thread holds at most `memory.mounts_per_thread` mounts: a path that would add more is `conflict` (`memory_mount_limit`, details `limit`). A request naming more than 32 is `invalid_argument`.
- Mounting locks the named memories `FOR SHARE` in ID order, so none is deleted before the mounts commit.

Mounts reach a thread in these ways:

- **New threads and forks** may name initial `memories`, added in the transaction that creates the thread. A fork also copies the origin thread's mounts; copied and named mounts count together.
- **Agent defaults.** An agent configuration's `memory_mounts` ([04](04-resources.md#agents)) join at the thread's **first acceptance**, before any run of the thread has sealed: each default whose name and memory the thread does not use yet is mounted. A default whose memory is gone refuses the start, and the entry fails with `invalid_argument` at `memory_mounts.{index}.memory_id`; defaults that would exceed the limit fail it with `memory_mount_limit`. Afterwards agent defaults are no longer added, so removing an agent default's mount keeps it removed. Session Space selections are evaluated separately at each business acceptance.
- **Child threads** adopt their parent run's standalone mounts, except memories deleted since, and then take their own agent's standalone defaults at their first acceptance. Space mounts follow [Session selection and Run views](#session-selection-and-run-views).
- **Archive** removes the thread's memory mounts with its environment mounts ([05](05-runs.md#waiting-cancel-and-fork)).

Mount edits affect later runs only. **Acceptance** freezes the thread's standalone mounts and applicable Space mounts, ordered by name, into `runs.memory_mounts`. Each entry holds `{name, memory_id, access, recall}`; Space entries also hold `space_id` and `roots`. The frozen set never changes afterwards.

## Execution

The attempt's plan session reads each frozen mount's memory, skipping memories deleted since acceptance, and the root agent's enabled `memory` tools. A record memory's plan also reads its provider, and the mount is skipped when the provider is disabled or its type is not registered. Only the root agent of the run's inline graph gets memory: inline subagents do not, and async children have their own runs.

For its file memories, the attempt builds the Harness `FileMemoryCapability` with:

- one `PostgresFileStore` per mount, bound to its memory, and a `FileMount` with the mount's name and access, the Run's frozen resolved file guidance and time zone, its `always_load` paths and a cursor key identifying the memory and visible roots; standalone memories use the memory ID;
- limits from `memory.*`: the file format, `context_bytes`, `always_load_bytes` and `write_retries`;
- the enabled file tools of the `memory` toolset, `file_view`, `file_grep`, `file_create`, `file_edit`, `file_append`, `file_move` and `file_delete`; tool permissions apply to their tool IDs `memory.file.*`. With the toolset disabled the run still receives its memories' context, with no tools;
- `Origin(run_id, principal_id)`, to which each tool call adds its ID;
- the run's memory cursors.

For its record memories, the attempt builds the Harness `RecordMemoryCapability` with:

- one record store per mount, opened when the attempt starts and closed when it ends, as [Memory Providers](#memory-providers) open them; a mount whose store does not open is skipped with a warning;
- a `RecordMount` with the mount's name, access and `recall`, and the memory's `guide`, or its `inherited_guide` when null;
- limits from `memory.*`: `record_chars`, `recall_limit`, `recall_bytes` and `recall_seconds`;
- the enabled record tools of the `memory` toolset, `record_search`, `record_list`, `record_add`, `record_update`, `record_delete` and `record_sm_get_profile`, with tool IDs `memory.record.*`. The last key offers the read-only `sm_get_profile` tool only for Supermemory profile stores. Profile reads use the same per-call checks as record searches. Disabling the tools leaves recall enabled for mounts that request it.

Recall is [the Harness's](../a13n-harness/21a-record-memory.md#recall): at a run's first input, each mount with `recall` searches for the input's closest records and adds them as untrusted data; a search that fails or times out skips that memory and never fails the run.

**Per-call checks.** Before each store call the store checks the run's principal under the run's frozen authority: `read` for reads, `run` for changes. A refusal is the store error `forbidden`, and a memory deleted meanwhile is `memory_deleted`; a record memory's provider disabled meanwhile is `unavailable`. Each fails only that tool call or recall. The effective access of a call is therefore the authority, intersected with the mount's access, intersected with the agent's tool configuration. A grant revoked during the run is caught by the attempt's authority renewal ([05](05-runs.md#claim-heartbeat-and-authority)). A record store's checks read the database in their own short session, and its backend call follows after the session closes. Record store calls are not paid dispatches and do not pass the run's call check ([05](05-runs.md#execute)).

**Cursors.** `runs.memory_cursors` maps memory-and-scope keys to the change-feed cursor of the context the run's history holds. A new run inherits a parent's cursor only when the mount name, memory and visible roots match; other mounts get full context. The `Boundaries` capability snapshots the capability's cursors together with the state it exports at each boundary, and the checkpoint commit stores that snapshot with the state pointer in the same fenced transaction ([05](05-runs.md#assignment-and-incorporation)); a completed or waiting outcome commits the final snapshot. A recovered attempt therefore starts from cursors that match its restored history, and context the lost attempt delivered after its last commit is delivered again. What the Harness does with the cursors is [its](../a13n-harness/21-file-memory.md#context-projection-and-cursors): context only at a run's first input, full when there is no cursor or the feed resyncs, changed paths otherwise, and cleared cursors after a context restore. A run's own writes appear in its thread's next change list.

**Read dependencies.** Ordinary and organization Runs use the same Harness observed-file guards, checkpointed inside `HarnessState` together with history. PostgreSQL validates them under the store row lock before file, revision, sequence or counter effects. Organization `processed_seq` confirmation remains independent: refusing a stale derived write does not confirm an entire round, and earlier successful writes remain visible.

**Crash recovery.** A process can stop after a write commits and before the next checkpoint. The write tools declare no recovery, so the recovered attempt reports an unknown outcome for that call, and the model reads the file, or searches the records, before writing again. A committed file revision keeps the run and tool call ID. Durable deduplication of repeated writes is not provided.

### Reply source evidence

Automatic recall and file-context observations feed the shared [reply memory source projection](../a13n-stream-protocol/00-overview.md#reply-memory-sources). The Service enriches root-agent observations with memory resource IDs from the attempt's frozen mount plan. Provider namespaces and credentials are never included. Inline agents do not inherit the root's source list; asynchronous children have their own Runs.

Applications receive `delta.item.memory_sources` with an assistant `TEXT_MESSAGE_END`, and the same values in that item's `content.memory_sources` through `GET …/runs/{run}/items`. The usual stream boundary determines durability: a message END alone does not commit a checkpoint. Sources use the existing display pages, tail and continuation, with no separate table or provider lookup on history reads. Attempt takeover retains committed delivery evidence for the same Run; another Run starts its own evidence. Old snapshots have no invented source list.

These are memories automatically loaded during this Run, not proof of which memories caused the answer. `records` excludes results discarded by the context budget; `files` excludes index-only paths and includes whether a delivered prefix was truncated. `sources_truncated` means the reference list itself is partial. Inherited conversation context, guides, and explicit memory tool reads are outside this projection. File cursors are change-feed positions, not atomic revision IDs. Source digests remain unchanged after external edits or deletion and cannot reconstruct old content. Current memory reads retain their own resource authorization; the Run read permission governs its saved evidence. Applications own source presentation and editing controls.

## Settings

| Setting                                                                         | Governs                                                                                  |
| ------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `memory.max_file_bytes`, `description_chars`, `frontmatter_bytes`, `path_bytes` | the file format every store call and API edit applies                                    |
| `memory.revisions_per_file`, `memory.max_total_bytes`                           | history retention and the per-memory byte total                                          |
| `memory.mounts_per_thread`                                                      | mounts per thread, checked when mounts are added and at acceptance                       |
| `memory.guide_bytes`, `memory.default_guide.record`                             | a guide's size, and the deployment's inherited record guide                              |
| `memory.context_bytes`, `memory.always_load_bytes`, `memory.write_retries`      | a run's memory context budget, its always-loaded share per memory, and tool CAS re-reads |
| `memory.record_chars`                                                           | a record's length, through the API and the record tools, at most 8000                    |
| `memory.recall_limit`, `memory.recall_bytes`, `memory.recall_seconds`           | records recalled per memory, a recall block's size, and the recall timeout               |

Loading refuses `always_load_bytes` above `context_bytes`, `frontmatter_bytes` not below `max_file_bytes`, `max_file_bytes` above `max_total_bytes`, a default guide over `guide_bytes`, and twice `providers.operation_seconds` not below the `memory_purge` policy’s `lease_seconds` ([09](09-runtime.md#settings)).

## Invariants

- A memory's changes are linearized by its store row lock, numbered without gaps, and each writes one revision per changed path in the same transaction.
- A change never overwrites content its caller did not name: tools and the API both write under a version check.
- Retained history and current content fit `memory.max_total_bytes`; only current content over it refuses a change.
- A change cursor never skips a change: pruning below it forces a full resync.
- A run's memory mounts are frozen at acceptance; its cursors move only with its checkpoints.
- Deleting a memory deletes its thread mounts and a file memory's files and history together, and every later call of a run holding it fails with `memory_deleted`.
- A namespace belongs to at most one memory, and never to a new one while a purge of it is pending.
- Deleting a record memory stages its namespace purge in the same transaction.
- No database session or transaction is open during a Memory Provider call.
