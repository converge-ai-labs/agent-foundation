# Projects, Threads, and Environments

## Design Position

A Project is the optional Harness UI concept for grouping working context and organizing project-bound root Threads. A Project may contain local roots, remote [Environment bindings](04a-devices-and-environment-bindings.md), Device [browser bindings](11-browser.md#device-browser-bindings), or a combination. It owns a mutable named ordered root list and Project-scoped creation configuration for project-bound conversations. Threads can run without selecting a Project. Harness UI defines no separate Workspace resource, Workspace root collection, or `WorkspaceBinding` input.

A Thread is one continuation-backed root or child conversation. It owns mutable sticky selections for Project, Agent, optional default Model, ordered local directory references, local Environment profile, additional Environment bindings and default mount, Harness Plugins, Environment Run Extensions and MCP servers. A Run can atomically patch those selections and captures their complete effective values before execution. Subsequent Project or Thread changes do not affect the admitted Run.

The user-facing working-context hierarchy is Project → Environment → working directories. Multiple local roots belong to one local Environment group; directory mounts and their execution scopes remain internal. [Environment selection](04a-devices-and-environment-bindings.md#webui-behavior) owns grouping, readable defaults and the lossless projection onto retained configuration.

The reserved [Bot Thread](12-bot-and-connector-ingress.md#identity-composition-and-workspace) remains projectless with a Host-owned source and an exclusive workspace under the selected configuration directory. Ordinary Thread mutation cannot repurpose it. Bot can create normal file-defined Projects and ordinary working Threads through application commands. It can also open captured Project Environments directly in its own Run while retaining its exclusive workspace as the default; [Bot's direct Environment contract](12-bot-and-connector-ingress.md#direct-environment-access) owns target discovery and policy.

## Projects

One file under `projects/` defines a Project:

```yaml
schema_version: "1"
kind: project
id: project-agent-foundation
name: Agent Foundation
position: 0
roots:
  - path: /work/agent-foundation
  - path: /work/design-notes
```

The conceptual root-identity projection is:

```python
class ProjectRoot(BaseModel):
    path: str


class Project(BaseModel):
    id: ProjectId
    name: str
    roots: tuple[ProjectRoot, ...]
    position: int
```

Source loading expands home paths and canonicalizes absolute roots without requiring the directories to exist. Roots are ordered, unique, bounded, and NUL-free. Retained configuration decoding validates their structure without resolving paths or consulting current filesystem availability. Missing or moved roots do not prevent catalog inspection, accepted-generation recovery, or unrelated Project use. Selected Run Environment preparation resolves and verifies every captured root as an accessible directory and rejects unavailable or duplicate normalized roots without falling back to projectless execution. The first local root is the automatic default when no other mount is explicitly selected. Local root aliases are derived from the ordered paths under [Directory Aliases](04a-devices-and-environment-bindings.md#directory-aliases). They identify Run-local mounts independently of opaque Harness mount IDs. Source normalization preserves a selected local directory when canonicalizing its path changes the derived alias. The selected profile's approved Host adapter determines whether those mounts preserve canonical Host paths or use virtual aggregate routes. Project position provides stable user ordering; recency is aggregated in storage from all associated non-archived Threads and does not belong in the file or a bounded Thread-list scan.

Project roots supply ordered path references to Threads that follow the Project. Files and worktrees remain in place. Removing a Project preserves the unresolved ID on associated Threads; a follower reports unavailable working directories, and admission requires an available Project.

### Project Creation Configuration

A Project combines working roots with resource selections for creating conversations: Agent, Environment profile, Harness Plugins, Environment Run Extensions, and MCP servers. These selections refer to the existing resource catalog; they are not embedded copies of Provider implementations, credentials, or runtime objects. Agent-owned Model and Capability choices retain their own composition authority.

Each Project owns one `defaults` combination in its file-backed resource, not a collection of named presets. Its optional fields are `agent`, `environment_profile`, `environment_bindings`, `default_environment`, `harness_plugins`, `environment_run_extensions`, and `mcp_servers`; null has the same fallback meaning as omission. Lists contain ordered, unique IDs and retain explicit empty selections. Old files without `defaults` remain valid. New root Threads selecting that Project automatically use it through the [configuration default rules](01-configuration-and-resource-catalog.md#global-defaults), with explicit creation choices taking precedence. Omitted selections retain the ordinary creation fallback behavior; an explicitly empty collection selects none, and nonempty collections replace lower layers as a whole. In an explicit Thread creation request, an omitted `default_environment` follows creation defaults, while explicit null selects automatic default resolution rather than inheriting the Project's named default. The Thread stores its resource selections and [working directory source](#working-directory-source). A new Thread's selected Project and effective configuration are inspectable before execution.

Editing a Project's creation configuration does not rewrite existing Thread selections. Its working directories change immediately for followers. Applying current Project selections to an existing Thread previews and updates only the axes explicitly present in the Project's default combination, including explicit empty collections. Unspecified axes retain the Thread's values. The action uses an explicit expected-version configuration mutation; it does not alter an admitted Run. Its preview includes the Thread configuration version, current and proposed exact configurations, a patch for the specified axes, and a canonical digest of the reviewed defaults. If the Project specifies remote bindings or a default environment, the patch selects the Project as the source of the whole directory bundle; the digest also covers that bundle. Apply names the reviewed version and defaults digest. Changed Thread selection or defaults rejects apply as stale; unrelated source edits do not invalidate the defaults digest. An empty combination produces an unchanged preview and cannot be applied. Preview allocates no Thread, Run, or continuation. Editing a selected shared resource's content retains its independently specified later-Run effects.

**Apply Project environments** selects the Project as the working directory source and applies its effective local profile. It preserves Agent, Model, Project association, Plugins, Run Extensions, and MCP selections. Omitted Project bindings replace with empty; the profile follows Project, global, then builtin creation precedence. Preview and apply use the Thread version and a digest of the effective environment replacement, including roots and resolved profile. Unrelated Project defaults do not invalidate this preview.

Project grouping does not imply that every Thread shares a worktree, native process, or remote sandbox. Human [Host Files and Terminal](webui/02-host-computer-sharing.md) operate on the server, not on the selected Agent Environment. No separate Environment browser or debug terminal is introduced.

### Current-directory Resolution

The full-terminal CLI uses [exact-first-root Project selection](07-interactive-cli.md#project-selection-and-resume): it reuses the Project whose first root equals the invocation directory, preserving all roots, or creates a single-root Project when none matches. It never silently adopts a containing ancestor. New conversations reject ambiguous exact matches; an explicit saved Thread can disambiguate its existing Project when that Project matches. Explicit CLI resume reassigns a root Thread from another, missing, or null Project to the invocation directory's Project through the ordinary expected-version configuration mutation, following its directories except when retaining Custom remote bindings. Resuming within the selected Project preserves the directory source and Custom choices. This changes later root Runs, not historical captures or existing child selections. Creation, resume listing, and explicit resume use the same App-owned matching rule. There is no CLI-specific Project type or separate Workspace resource.

The containing-directory query below remains available to embedding adapters and is read-only. Its ancestor matching is an explicit adapter policy, not the CLI launch default.

The App can resolve a normalized current working directory to a Project for a local surface. Only each Project's first root participates in this launch lookup; later roots are additional Run mounts rather than independent Project entry points. A current directory equal to or beneath a first root matches that Project. The most specific containing first root wins, while an equally specific path shared by several Projects is ambiguous.

Resolution returns a configured Project or an unmatched or ambiguous outcome. It never creates a Project, adds or reorders roots, or makes the launch directory a surface-owned authority. The selected Project retains its configured first root as the default working directory represented by its derived mount alias, even when the current directory is a descendant. A surface that does not expose Project management can use this result as its new-Thread context and default Project filter.

## Threads Without a Project

When neither creation input nor an explicitly configured global Project default selects a Project, the App creates a Thread with `project_id: null`. An explicit null creation selection suppresses the global Project default; an omitted selection can use it. Collaboration-created Threads preserve their source Thread's optional Project, including null. No placeholder Project or Project roots are created. Without explicit local roots, its Run composition adds no local root mounts or local root Skill sources. Projectless Threads can also explicitly select local directory references; Project association is not their authority. Global guidance, global Skills when selected, installed content, and the selected configuration directory remain available under their ordinary contracts.

Without an explicitly selected Environment default, the default working mount is `thread-files`, with `tmp/` as its working directory. This applies to relative file paths and omitted shell cwd; built-in modes retain their selected execution policy. A custom adapter's file-only Thread mount does not acquire shell support. Child Threads inherit the parent's optional Project selection and receive their own scratch area. Explicitly selected but missing Projects still fail; they never silently turn into projectless execution. Existing project-bound Threads and CLI exact-cwd selection remain unchanged.

## Thread Identity

Generated [Schedule Threads](16-schedules.md#targets) are independent hidden roots. Their owning Schedule controls retention and deletion.

[App-owned Threads](15-app-plugins.md#app-owned-threads) are owner-only independent roots with an intrinsic App source and optional navigation hiding.

```python
class ThreadMetadata(BaseModel):
    version: int
    title: str | None
    archived: bool


class Thread(BaseModel):
    thread_id: ThreadId
    parent_thread_id: ThreadId | None
    created_at: datetime
    updated_at: datetime
    metadata: ThreadMetadata
    configuration: ThreadConfiguration
    initial_state: ObjectRef
    continuation: ContinuationRef | None
```

A root Thread has no parent. An async child records its immediate parent and shares no mutable runtime object with it. The selected `HarnessState.thread_id` equals the Harness UI Thread ID; Harness UI does not add a second Session identity for the same conversation.

Current Run receipts, status, subscribers, steering queues, and live output remain process-local. A Thread can exist with no live Run. Thread creation calls `HarnessState.new()` once, uses its generated `thread_id` as the Harness UI Thread ID, and publishes that empty value as `initial_state`. The Thread initially has metadata version one and no selected continuation. Its first admitted Run uses `initial_state`; a complete root model-request checkpoint can select the first continuation before model output, followed by valid terminal checkpoints under the [continuation policy](03-local-storage-and-recovery.md#run-composition-and-continuation). The first saved authored input supplies the automatic conversation title/excerpt without replacing an explicit title.

Title and archive state form one metadata compare-and-select head independent from sticky configuration. A metadata command names the exact expected metadata version and atomically updates either or both fields. A changed head increments once; a no-op can retain its version. Title can be explicitly cleared. Root archive is rejected while that Thread has a current-process root operation, or while a Coordinator has an active unarchived owned worker, so active work cannot become hidden mid-Run. Child metadata changes require the parent-scoped child boundary.

## Thread Links

Thread Links are bookmarks owned by a root Thread. A `worktree` link records an absolute local `path`; a `url` link records an absolute HTTP(S) `url`. Both record an optional `label`, `created_at`, and `updated_at`. Identity is the Thread, kind, and canonical path or normalized URL. In Full Control with Host Git available, registering a path inside a Git worktree uses its Git top-level. Elsewhere, an absolute Host path is normalized lexically. Upserting the same reference changes its label only when the label differs.

Links are stored independently of `ThreadConfiguration`, Run composition, and continuation state. They confer no filesystem access and never add a mount, alter `local_roots`, or change the Run's working directory or preparation checks. A missing worktree leaves a usable bookmark record. Unlinking removes the record only. Fork and message branching copy the source Thread's explicit links into the new Thread transaction; subsequent edits are independent. Context compaction preserves the records.

[Runtime tools and projection](05-runtime-subagents-and-surfaces.md#thread-link-tools) and the [WebUI workbench](webui/04-workbench-interaction.md#thread-links) present the same Thread-owned references. An unlinked Thread needs no runtime block until it has a link or must clear a previously delivered block.

## Thread Fork

An authenticated human forks an independent ordinary root through `fork_thread(thread_id)` / `POST /api/threads/{thread_id}/fork`. Coordinators, their workers, async child Threads, and internal Memory/Live Threads cannot be forked. The command returns the new `ThreadSummary`, admits no Run, and never calls a Model. The WebUI Thread action menu offers **Fork conversation** only for eligible Threads, prevents duplicate clicks while pending, and opens the new Thread after success. Failures remain visible beside the source.

A fork has a new Thread ID and creation time, a numbered copy of the source title, archive/star selections, excerpts, and sticky configuration values. [ACP forks](14-agent-client-protocol.md#setup-and-workspace) save the requested local roots and default mount with the copy. Its metadata and configuration versions start at one. It copies the complete selected saved Harness state through `HarnessState.fork()`: model history, compact display history, notes, embedded tasks, explicit stored values, and retained inline subagent state/references. A saved continuation also retains its composition provenance, pending decisions, accepted deferred input and memory cursors. Configuration inspection reports the fork’s own next selection and omits the source capture until the fork has a Run of its own. Subsequent conversation and file changes belong independently to each Thread.

All existing Thread-owned files, including retained attachments and scratch, are copied into the new Thread directory. Attachment identities and relative paths remain valid there. Historical message text and absolute paths remain historical; current Environment instructions identify the new Thread mount. Symlinks are copied as links without traversing their external targets. Project directories, remote targets and sandboxes are not cloned. Portable Environment runtime state is reset by Harness fork semantics. Async child Threads are not recursively copied. Live operations, receipts, subscriptions, browser drafts, execution/completion markers and usage accounting are not duplicated.

Fork reads one complete selected checkpoint, including while the source has an active Run; unsaved live output is excluded. The source role, metadata, configuration and selected continuation are checked again when publishing the new Thread. A concurrent change returns a conflict rather than publishing a mixed snapshot. File copying and immutable publication finish before the new Thread becomes visible. Copy or publication failure leaves the source unchanged and removes any partially copied destination directory; unreferenced immutable objects follow the ordinary publication lifecycle. Repeated successful requests create distinct copies, so clients do not automatically retry an uncertain outcome.

Message branching creates a new ordinary root through a saved assistant reply. It uses a stable turn identity and the saved source revision. During a Run, available replies come from history captured at admission. A stopped or failed Run can branch from saved progress, and the last completed checkpoint can supply an original boundary lost to compaction. A branch starts with fresh execution state and independent usage, retains referenced input attachments, and uses the source configuration and current external environment. Full forks and reply branches receive the next available numbered title in their Project, starting with `(2)`.

### Edit a sent message

`POST /api/threads/{thread_id}/edit-message` accepts an ordinary composer input and a selection from `branch-points`: the turn key and its expected edit source (a saved revision or an active Run receipt). Eligibility is limited to authenticated users on unarchived, independent ordinary Native and ACP roots. The target must be an authored user input with an exact native and visible transcript boundary. An active Run exposes its fresh input as well as eligible earlier inputs. Steering, forwarded inputs, input-free resumes, and ambiguous or unavailable boundaries do not supply new editable turns. Retained attachment references may be kept or removed; current Skill references use normal composer validation.

Submitting an edit stops the selected active Run and waits for bounded settlement before changing history. Stop failures, timeouts and stale selections leave the rewind unapplied. Successful selection replaces the Thread's linear Continuation with the prefix before the input; native context and retained display history are cropped independently. The Thread ID, configuration, retained files and Environment runtime state survive. The discarded suffix's deferred decisions, completion, execution and compaction state are cleared. The command admits the edited input to the same Thread and returns the new Run receipt and rewind revision. A client with an uncertain response first reconciles the saved history and root activity before sending again.

## Coordinator

A Project can contain multiple Coordinators. A Coordinator is a durable role of an independent root Thread, not a singleton Project binding or a new conversation type. Human creation through `create_thread(coordinator=True)` / `POST /api/threads` with `coordinator: true` establishes this role atomically with the Thread and configuration head. Creation requires an accepted Project and cannot combine Coordinator role with worker ownership or child lineage; omission defaults to an ordinary root. Creation admits no Run; first-message submission remains a separate operation. An authenticated human promotes an ordinary project-bound root through `promote_coordinator(thread_id)` / `POST /api/threads/{thread_id}/coordinator`. Promotion requires an accepted Project, an unarchived inactive root, and no pending decisions. It preserves the Thread ID, title, history, drafts, configuration and URL; it creates no Run and calls no Model. Concurrent promotion of the same eligible root is idempotent; promotion of different roots creates independent Coordinators. Workers and child Threads cannot be promoted. Promotion is one-way, with no demotion, adoption, owner transfer or nested Coordinator operation.

`ThreadSummary.role` is `ordinary`, `coordinator`, or `worker`; `coordinator_thread_id` identifies a worker's owner and is otherwise null. `auto_followup` is a boolean only for Coordinators and is otherwise null. `unarchived_worker_count` counts a Coordinator's directly owned, unarchived worker roots, regardless of execution state; it is zero for other roles. [Thread-scoped sharing](webui/05-scoped-sharing.md#scope-and-permission) includes a Coordinator’s owned workers and redacts the owner ID when the worker itself is the grant target. Roles are derived from the durable Coordinator and worker records, not duplicated in Thread metadata. Projects have no canonical Coordinator field. Each new Coordinator starts with `auto_followup=true`. `set_auto_followup(thread_id, auto_followup)` / `PATCH /api/threads/{thread_id}/coordinator` changes only that notification setting, with last-write-wins semantics and Thread invalidation. It neither changes role nor admits a Run.

Coordinators can create only owned workers through their model tools. A Coordinator owns workers newly created by its `create_worker` tool or explicitly assigned by an authenticated human at creation through `POST /api/threads` with `coordinator_thread_id`. Model-tool callers cannot supply an owner: the Host derives it from the source's durable identity. Human creation validates an unarchived Coordinator and an available same-Project selection; it uses ordinary explicit creation defaults. `coordinator=true` and a non-null owner are mutually exclusive. Each worker is a root with `parent_thread_id=null`, its own history, drafts, configuration, admission, steering, cancellation and pending decisions. Ownership is a flat, immutable, same-Project relation separate from subagent lineage. Coordinators and workers cannot change or clear their Project; other sticky selections remain editable. A worker cannot create another root. Human-created roots without an explicit owner, model-created independent chats and unrelated conversations remain independent; promotion never adopts them.

Archive preserves role and ownership, with explicit Restore required before execution. Renaming or removing a Project resource does not delete saved roles or history. Turning off automatic follow-up retains all role capabilities and worker ownership.

When `auto_followup` is enabled, the WebUI Host attempts to run or steer a Coordinator after one of its owned workers settles, and on an admitted human submission to an initial-state owned worker. Human inspection and execution remain unrestricted ordinary root operations. No separate worker execution API, durable delivery queue, Project-wide stop or approval aggregation is added. [Runtime instructions and notifications](05-runtime-subagents-and-surfaces.md#coordinator-instructions) own coordination behavior; [browser presentation](webui/04-workbench-interaction.md#coordinator-entry) reflects the role and ownership.

## Sticky Thread Configuration

```python
class AgentResourceSource(BaseModel):
    agent: AgentId


class MarkdownSubagentSource(BaseModel):
    markdown: SubagentId


class LiveAgentSource(BaseModel):
    kind: Literal["live"]
    id: Literal["live"]


class AcpAgentSource(BaseModel):
    kind: Literal["acp_agent"] = "acp_agent"
    id: ResourceId

AgentSource = AgentResourceSource | AcpAgentSource | MarkdownSubagentSource | LiveAgentSource


class ThreadConfiguration(BaseModel):
    version: int
    project_id: ProjectId | None
    agent_source: AgentSource
    default_model_id: ModelId | None
    model_controls: ModelControlSelection
    working_directory_mode: Literal["custom", "project", "coordinator"]
    local_roots: tuple[str, ...]
    environment_profile_id: EnvironmentProfileId
    environment_bindings: tuple[EnvironmentBindingSelection, ...]
    default_environment: str | None
    browser_bindings: tuple[str, ...]
    harness_plugin_ids: tuple[PluginId, ...]
    environment_run_extension_ids: tuple[RunExtensionId, ...]
    mcp_server_ids: tuple[McpServerId, ...]
```

The stored resource selections are exact. The local profile is sticky and independent of the directory source. [TUI resume](07-interactive-cli.md#project-selection-and-resume) refreshes MCP IDs through an expected-version mutation. A null `default_model_id` follows the selected Agent's current Model; a non-null ID persists independently of edits to that Agent's Model reference.

`model_controls` stores supported Native `thinking`, `fast`, and `reasoning_mode` choices. An omitted or null choice inherits the effective Model setting; `false` is an explicit choice. A missing Model or incompatible saved controls are reported in configuration inspection and fail admission. Controls that follow an Agent can become incompatible after a YAML reload; the owner can replace or clear them without changing the Agent.

Each fresh Run, including automatic delivery and worker wakeups, resolves explicit per-Run overrides over Thread selections over Agent and Model defaults. A control-only override applies to the effective Model, and an explicit different Model excludes the Thread's controls. An explicit raw service tier displaces saved Fast; the request cannot provide both Fast and service tier. Prior Run selections remain part of their capture. Deferred continuation and restart retain their captured choices according to the continuation and recovery rules.

The internal `LiveAgentSource` is created only for the persistent projectless [Live executor](10-live-mode.md#configuration-and-executor). It cannot be selected by ordinary Thread creation or mutation. Its workspace and restricted composition are App-owned.

A new root Thread resolves its Agent resource from explicit creation input, the selected Project's Agent default, or the root YAML Agent default. It stores an `AgentResourceSource` for a native Agent or an `AcpAgentSource` for an external ACP Agent. Other axes follow the shared creation precedence and store the exact result. Root Threads cannot select a Markdown subagent as their source; that concise format depends on a parent Agent capture.

A child Thread stores the selected roster entry as either an Agent resource or Markdown subagent source. Project, local roots, Environment profile, remote bindings, default mount, and Run Extensions default from the admitting parent capture. Agent-resource children use their own Plugin and MCP defaults when present; Markdown children inherit the admitting parent capture's exact Plugin and MCP lists. After creation the child owns these stored selections independently. Agent-resource children start with a null default Model and retain their independent Model selection. Markdown children inherit the admitting parent Model and reject a non-null `default_model_id` rather than silently ignoring it.

### Working Directory Source

A working directory bundle contains ordered local roots, remote Environment bindings, the optional default environment, and ordered browser bindings. `working_directory_mode` selects one source for the whole bundle:

| Mode          | Source                                                                                    |
| ------------- | ----------------------------------------------------------------------------------------- |
| `custom`      | The Thread's saved bundle.                                                                |
| `project`     | The associated Project's roots and defaults, including browser bindings.                  |
| `coordinator` | The direct owner's effective bundle, including an archived Coordinator's saved selection. |

Followers store empty collections for roots, Environment bindings and browser bindings, and a null default environment. The mode distinguishes follower storage from a Custom empty browser selection. Project follow requires a Project ID; Coordinator follow requires an owned worker in the Coordinator's Project. Coordinator resolution stops at the owner or its Project. Missing sources are reported as unavailable. Project/Coordinator updates affect effective directory projections and future admission; admitted and retained Run compositions stay unchanged. Projections and previews expose both the source and effective bundle. The local execution profile, Model, Agent, Plugins, Extensions, and MCP choices retain their independent rules.

An owned worker defaults to Coordinator follow. Other new Project-bound root Threads default to Project follow. An explicit directory field selects Custom using creation precedence for omitted fields; projectless roots default to a Custom bundle with no working directories and the legacy `host` browser. Child, Bot, Live, Memory, and App Threads always use Custom. A fork or reply branch copies the source and stored bundle from the original Thread.

`Project.defaults.browser_bindings` inherits the legacy `("host",)` on omission. Explicit `[]` disables all browser bindings. Root creation resolves each axis from explicit input, the effective Coordinator bundle for a worker, Project defaults, then built-in defaults. A browser-only Project opens no remote Environment Sessions and falls back to Thread Files for its working directory.

Patching one of the four fields freezes the full effective bundle into Custom mode; a legacy three-field directory patch preserves the effective browser list when the source is available. Switching to a follower clears all four stored fields. Unlinking a Project follower starts from the projectless Custom default rather than retaining the former Project's browser authority. Existing Custom and legacy rows receive `host` on upgrade; preexisting follower headers remain empty.

## Configuration Patch and Run Admission

Ordinary and child Threads can change configuration before, during, or after a Run. The internal [Live Thread](10-live-mode.md#configuration-and-executor) instead follows root Live settings and rejects ordinary configuration or Run-only Model/Environment overrides:

```python
class ThreadConfigurationPatch(BaseModel):
    project_id: ProjectId | None | Unset
    agent_source: AgentSource | Unset
    default_model_id: ModelId | None | Unset
    model_controls: ModelControlSelection | Unset
    working_directory_mode: Literal["custom", "project", "coordinator"] | Unset
    local_roots: tuple[str, ...] | Unset
    environment_profile_id: EnvironmentProfileId | Unset
    environment_bindings: tuple[EnvironmentBindingSelection, ...] | Unset
    default_environment: str | None | Unset
    browser_bindings: tuple[str, ...] | Unset
    harness_plugin_ids: tuple[PluginId, ...] | Unset
    environment_run_extension_ids: tuple[RunExtensionId, ...] | Unset
    mcp_server_ids: tuple[McpServerId, ...] | Unset
```

Omitted fields retain the current Thread value. `model_controls` replaces the whole selection (`{}` clears it). A changed Agent or `default_model_id` clears the dependent controls unless the same patch supplies a replacement. An empty collection disables all resources on that axis. A non-empty collection is the exact ordered enabled set. There are no retained disabled association rows.

A configuration mutation command contains an exact expected version:

```python
class ThreadConfigurationMutation(BaseModel):
    expected_version: int
    patch: ThreadConfigurationPatch
```

Every non-empty patch, including one admitted with Run input, requires `expected_version`. A root Thread patch rejects a Markdown `agent_source`; a child Thread can replace its source with either form. A Run admission with no configuration patch can omit the expected version because it does not write the configuration head. The combined admission operation:

1. loads the current Thread configuration;
2. rejects a non-empty patch whose required expected version differs;
3. applies and validates the patch;
4. commits the new exact configuration and incremented version;
5. captures the accepted generation, the Thread's effective directory bundle and complete Device/Environment binding inputs before returning an admission receipt or scheduling preparation;
6. resolves and publishes the immutable Run composition from those detached inputs;
7. closes all transactions before native construction or external I/O;
8. starts the Harness Run with the selected continuation's `HarnessState`, or the Thread's immutable `initial_state` when no continuation is selected.

A follow-mode patch rejects accompanying directory fields and clears the stored bundle. Selecting Custom or supplying a directory field detaches the bundle, seeding omitted fields from the current effective configuration. Clearing the Project of a Project follower without an explicit directory selection leaves an empty Custom bundle. A Project change without a mode change retains the source (Custom retains its bundle). Local ACP configuration and Run admission require Full Control for local execution (`acp_requires_native_environment`). Device bindings follow the same working-directory rules as native Agents. A Project or Coordinator edit can make a follower incompatible; the follower reports the conflict when inspecting or admitting it.

The accepted patch applies to this Run and subsequent Runs. A separate update during an active Run is allowed but affects only the next admission. Steering never changes captured configuration. Active ACP session retirement follows the [ACP session contract](14-agent-client-protocol.md).

Root prompt admission also accepts an optional Run-only `environment` patch with local roots, local profile, remote bindings, default environment, and browser bindings. Omitted axes retain the Thread selection; empty lists clear that selection; explicit null clears only the default environment. The resolver validates the resulting combination and captures it before runtime entry without changing the Thread head or its version. Unknown profiles and failed preparation never fall back to another mode. Environment state continues to use the captured profile's existing binding key. Paths reference the same files across mode changes.

Deferred responses, including automatic interaction timeout responses, retain local roots, Environment profile, remote bindings, default environment, and browser bindings from the selected continuation's captured composition unless response admission explicitly mutates that axis. Unrelated configuration mutations do not drop captured environment selections. The retained ID is resolved against the accepted generation; this does not freeze a custom profile's old recipe. A later ordinary prompt without an override again follows the Thread selection. Delayed child auto-continuation checks the captured parent's configuration version, the child's version, the accepted generation, and the Coordinator configuration version when the parent follows its Coordinator. New child Threads inherit the admitting parent's captured profile; existing child Threads retain their independent configuration when resumed.

## Thread Queries

Root Thread lists use opaque keyset cursors over descending `(sort_time, thread_id)`. The default `updated` sort retains `updated_at`; `activity` uses saved conversation activity with creation-time fallback, and `touched` uses [navigation recency](03-local-storage-and-recovery.md#navigation-recency). The selected sort, optional Project filter, query, archive filter, and root-only shape are bound into the cursor. The WebUI active-separated view also binds its active/inactive filter shape; current-process activity membership is a live observation, not a cursor snapshot. Child execution and transcript pages likewise use deterministic opaque cursors for their own stable order. A cursor from another query shape is invalid rather than reinterpreted as an offset.

The summary projection exposes metadata and configuration versions, selected resource IDs, continuation state, and current-process activity without exposing a storage contract. The detail projection adds deferred requests and available actions. Transcript entries are bounded typed presentation values derived from the selected `HarnessState`; they are not serialized Pydantic AI messages and do not authorize continuation.

Project recency is the maximum `updated_at` over every associated non-archived Thread. The repository computes it as an aggregate independent from page limits, so Projects with older or child Threads are not omitted by an arbitrary scan bound.

## Environment Profile and Binding

A Thread selects one local-root Environment profile defined by [Extension Discovery and Management](01a-extension-discovery-and-management.md#environment-provider-discovery-and-profile-resources), plus optional [Device Environment bindings](04a-devices-and-environment-bindings.md). The latter contract owns normalization, remote-only Projects and explicit default selection. A profile chooses one installed Provider plus Harness UI Host adapter configuration; it does not represent the provider target identity.

Harness UI owns two built-in modes:

| Mode                                   | Stable profile ID     | Project Provider    | Execution semantics                                                                                                           |
| -------------------------------------- | --------------------- | ------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| **Full Control**                       | `environment-native`  | Direct Local        | Commands run directly as the Host user with ambient filesystem and Host networking                                            |
| **Full Control · envd**                | `environment-envd`    | Local Envd over EIP | Host-user execution with disabled sandbox and inherited networking; desktop disabled                                          |
| **Full Control · envd + Computer Use** | `environment-desktop` | Local Envd over EIP | Same execution authority with explicit Host desktop observation and input                                                     |
| **Sandbox**                            | `environment-sandbox` | Local Envd over EIP | Envd applies restricted grants and inherited Host networking, including localhost to the complete Session worker; no fallback |

Full Control with Direct (`environment-native`) is the omission fallback only while creating a root Thread for compatibility. A later missing or failed selected profile never falls back. The built-in profiles are fixed release-owned recipes and cannot be shadowed by configured profile resources. Sandbox defaults to `egress.mode: inherit`, allowing outbound network access and Host localhost services while retaining filesystem and process isolation. This network access is subject to Host routing and firewall policy. On Windows the built-in Sandbox selects `restricted.full_disk_read: true`: commands and file operations may read ambient Host files, while writes are limited to the Project grants, Thread scratch and private worker state. This is a write-confinement boundary, not Host-file confidentiality. Envd control and transport credentials remain denied. Default Windows command search roots contain the selected shell directory, System32 and existing absolute Host PATH directories in their original order; explicit launch roots override this default without inheriting Host credential environment variables. Linux and macOS retain grant-scoped reads. Custom Local Envd profiles retain explicit read scope and `deny` or `controlled` egress; omitted Session configuration uses the platform Sandbox default, while the launcher supplies the Device's deployment ceiling.

For each captured Project root, the App:

1. resolves the exact Provider and approved Host adapter;
2. loads current Host-authoritative state under the complete binding key;
3. asks the adapter to materialize root-specific validated Provider configuration;
4. performs any required explicit management under App policy, publishes its observed state, and supplies an `EnvironmentSource` whose `ensure_ready()` returns the authorized fixed-target connector;
5. constructs the deterministic Harness Project mount set;
6. adds the dedicated user Skill mount when the Run root Agent selects `skills`, unless an exact Host-path-preserving Project mount already owns that root;
7. adds the selected configuration directory and Thread file area under the contracts below; and
8. creates fresh selected Environment Run Extensions around that aggregate.

Full Control with Direct opts into Direct Local's complete Host-process environment inheritance for every native command, including commands on the Thread file mount. Per-command environment set/unset operations are unrestricted by a key allowlist and override that inherited baseline without changing the Host process. Values such as PATH, proxy settings, and exported credentials remain runtime-only and are not stored in Run compositions or Environment state. Existing Full Control selections receive this behavior without editing configuration. Sandbox and custom profiles retain their own environment policies; shell aliases, unexported variables, and interactive startup files are not part of process environment inheritance.

The Provider configuration and adapter do not own the Project root list. The adapter receives one root at a time, can reject roots it cannot represent, and explicitly declares whether aggregate paths preserve Host spelling. The user Skill root follows [Environment Skill Sources](02b-environment-skill-sources.md). It ordinarily uses a separate Host-owned Direct Local file-only route, but reuses an equal Host-path-preserving Project mount rather than creating a route conflict; neither form changes Project roots or adds separate Project Environment-state publication.

### Aggregate Path Layout

The Full Control and Sandbox adapters preserve Host paths. Harness UI assigns each Project mount an explicit Harness `mount_path` equal to the captured root's canonical Host path. The first and later roots are therefore addressed by their real paths in model context, file tools, returned file results, explicit shell working directories, File Context, and Skill sources. They are addressed through those canonical routes, including when one is the default mount.

Full Control with envd uses native `full_control` command preparation, disabled sandbox and inherited egress. Computer Use is separately selected by `environment-desktop`; it grants computer operations on Project and Thread-file mounts only. Host configuration, Skill and other auxiliary file mounts retain their own ceilings. Live and memory execution retain their existing restricted composition. Selecting a profile never rewrites active Run captures or other Threads.

This shared spelling does not merge execution authority. Full Control with Direct translates the aggregate suffix to a Project-root-confined Direct Local file operation or initial command working directory; after a Host command starts, the ordinary Host shell and descendants remain unrestricted and can use `cd ..`, absolute paths, Host networking, and other ambient Host-user authority. Sandbox translates the same aggregate suffix to a Provider-local EIP path; Local Envd resolves it inside the Envd-managed Session worker. The Host supplies fixed directory grants, a platform read scope and `egress.mode: inherit`; Envd preserves path spelling and enforces the same policy for files and commands. The Session working directory supplies defaults, not confinement.

Custom Local Envd profiles may select Linux `filesystem` Sessions. Harness UI projects the same Project roots, read-only Thread attachments and writable Thread scratch grants, checks protected Host roots, and preserves the selected mode. Runtime status recognizes both `filesystem` and `restricted` launch policies as Sandbox policies and reports their configured roots. Filesystem mode retains Envd's documented metadata limitations; the built-in Sandbox profile continues to select `restricted`.

An explicit shell `cwd` is an aggregate mount selector in both modes. It must resolve within an available route and cannot contain `..` traversal segments. Relative or omitted `cwd` starts from the selected mount's working directory: the Project root for a Project mount, or `tmp/` for the Thread file mount. This selector rule does not claim to confine a Full Control command after launch: a script such as `cd .. && pwd` runs with ordinary Host semantics. In Sandbox the same script remains subject to the Session's fixed grants and network mode, not a per-command policy.

An approved custom adapter that explicitly preserves Host paths receives the same aggregate layout. Other adapters omit `mount_path`. Harness routes each directory through `/environment/<alias>` and also routes `/workspace` to the selected virtual default mount. A canonical-looking aggregate route is presentation and routing metadata, never proof of Provider authority.

The same adapter decision applies to the dedicated Direct Local user Skill mount. A Host-path-preserving profile exposes its canonical resolved `~/.agents/skills` path; a virtual-layout profile routes it as `/environment/user-skills`. When a Host-path-preserving Project mount already has that exact path, Harness UI omits the duplicate dedicated mount and routes the user Skill source through the Project mount. Otherwise internal mount aliases, opaque mount incarnations, permission ceilings, Environment-state keys, and source precedence are unchanged by presentation layout.

Harness UI selects preparation under its own Host policy; Service Template preparation and retention settings are not Harness UI resources. Harness registration is inert. It calls the same readiness boundary on first dependent use and opens one execution per used mount; App prewarming does not transfer or duplicate a Run execution.

### Configuration File Mount

When the App has a selected configuration path, every root or child Run exposes its parent directory through a `configuration` mount. This is the actual selected directory, normally `~/.a13n-harness-ui`, not a fixed home-directory guess; `--config` selects a different parent. It is a Host Direct Local read/write file-only mount with no shell, process, output, or port operations. It remains available without a Project and under Sandbox. It grants no additional command authority: Windows Sandbox may already read configuration files through its broad read scope, while writes still require this file-only route. Host-path-preserving profiles expose the canonical directory path; virtual profiles use `/environment/configuration`. An existing mount with that exact canonical path is reused instead of creating a conflicting route. No configuration mount is added for an embedding App without a selected configuration path.

The directory is not a Project and does not contribute Project Skills or change the working directory. It has no Environment-state head. Agent file edits use the same stable-read, complete validation, and accepted-generation rules as human edits; invalid edits leave the accepted generation active, and active Runs retain their captured configuration. Process settings still require restart. This is explicit read/write access to the selected directory, not just its root YAML; it is not a promise to hide other files located there.

### Thread File Mount

Each App-prepared root or child Run receives a `thread-files` mount for its own Thread file area. The [storage contract](03-local-storage-and-recovery.md#thread-files-and-automatic-scratch-cleanup) owns its persistence and cleanup. The mount contains `tmp/` for scratch work and `attachments/` for submitted inputs. Built-in Full Control and Sandbox modes bind this area as a separate root using the selected adapter and profile; model-facing paths follow the same canonical-host-path rule as Project roots. Scratch files are usable through real Environment file operations and shell cwd selection, not merely through a path mentioned in a prompt. This mount's default working directory is `tmp/`; it is the default mount when no Project is selected.

Sandbox shell access follows the Thread's Session boundary, not its selected cwd. Captured Project roots and that Thread's file area share one Session, with Project access selected by the adapter, attachments read-only and scratch read-write. Unrelated Host paths remain outside its write grants (and outside its read grants except under Windows broad disk reads). Other Threads use separate Sessions on the same Device. Custom adapters receive a Host Direct Local file-only mount rather than silently interpreting a Host directory as a remote Provider workspace. Availability and permission ceilings remain authoritative. Release-owned guidance tells the model to preserve attachments and to copy valuable results out of scratch.

When an Agent selects `native_image_generation`, UI instantiation supplies the Harness Capability with a saver that writes a uniquely named image under the current Run's `thread-files/tmp/` through the Environment file boundary. This applies to roots and children, with or without a Project, and to Host-path and virtual-path layouts. It returns the aggregate file path only after the write succeeds. Generated images are scratch outputs, not submitted attachments; transcripts and continuation messages contain the saved references rather than generated image bytes. Scratch retention and pruning apply unchanged. Keeping an image long-term requires copying or publishing it outside scratch.

This mount is not a Project binding or a durable shell-process recovery store. It publishes no Environment-state head. Finalization closes its Run-local Environment like other mounts while retaining the files themselves. Child Threads have their own file area; no parent's file authority is implicitly inherited.

## Host-authoritative Environment State

Full Control and Sandbox bind local Project roots as Provider configuration, preserve their Host paths in the Harness aggregate namespace, and ordinarily retain no portable re-entry state. Additional Device bindings use the separate [binding-state identity](04a-devices-and-environment-bindings.md#state-and-connection-ownership), not the local-root key below. Their identical path presentation does not change their distinct Direct Local and isolated EIP execution authority. A stateful Provider can return `EnvironmentState` for one root.

Harness UI uses one private binding identity:

```text
Thread ID
+ Environment profile ID and normalized profile digest
+ Host adapter key
+ normalized Project root path
```

The profile digest reuses the accepted generation's canonical normalized content for `provider_key`, Provider configuration, Host adapter key, and adapter configuration. It excludes filename, YAML formatting, comments, and display-only fields. State lookup, supplied-state comparison, and publication use exactly that identity. Existing authoritative `None` does not permit fallback from `HarnessState.environment_states`. Continuation Environment state is a portable observation only and can be adopted only through an explicit import boundary.

Changing the selected Environment profile or any behavior-affecting normalized content produces a different state identity. Presentation-only edits preserve it. Switching back to the same compatible identity can recover its previous state. Removing and later restoring the same Project root behaves similarly. State is never shared merely because two Threads select the same Project.

## Root Run Environment Flow

```mermaid
sequenceDiagram
    participant Caller
    participant App
    participant Store
    participant Provider
    participant Harness
    participant Connector as EnvironmentConnector
    Caller->>App: Input and optional Thread configuration patch
    App->>Store: Apply patch, load continuation and authoritative target state
    App->>App: Capture roots, profile and authorized bindings
    App->>Provider: Explicit target management when required
    Provider-->>App: Outcome and observed EnvironmentState
    App->>Store: Conditionally publish changed management state
    App->>Harness: Fixed-target EnvironmentConnector objects, mount policy and extensions
    Harness->>Connector: Open independent EnvironmentExecution scopes
    Harness->>Harness: Execute operations and close EnvironmentExecution scopes
    Harness-->>App: Result and HarnessState
    App->>Store: Publish and select continuation
```

Management outcome publication retains known state even after a partial failure or cancellation. Equal state performs no write. Opening an Environment execution does not create or replace a target and requires no target-state writeback on Run exit. Management-state and continuation publication are independent facts and do not roll one another back.

## Async Child Environments

A newly delegated child Thread initializes Project and Environment profile selections from the parent Run capture. Every child segment later uses the child Thread's own current selections and can apply an explicit patch before resume.

Each segment receives authorized Environment sources and fresh Environment Run Extensions, and opens independent execution scopes on first use. It never borrows the parent's entered Environment facade. A descendant initializes from its admitting child capture under the same rule.

## Local EIP Runtime

Harness UI reads the installed `a13n-envd-client` distribution version through `importlib.metadata` when managed acquisition is requested. The client is co-versioned with the native daemon. A stable Python version selects the same canonical native version; a PEP 440 RC such as `0.0.5rc1` selects `0.0.5-rc.1`. The application derives the GitHub Release tag and archive name from that version and the current OS/architecture; it has no packaged native version resource, latest-release lookup, or per-target hashes, sizes, or asset catalog.

Source version `0.0.0`, missing distribution metadata, and unsupported or invalid version metadata fail managed acquisition without selecting a release. They do not prevent Full Control or an explicit validated executable override. Sandbox resolves only the managed executable or that override, which still passes executable-version validation; Envd validates the requested Session against its deployment ceiling. It does not search ambient `PATH` or download a binary for Full Control execution.

Acquisition delegates to a verified same-target cached executable that supports native `update`, passing the client-selected exact version and destination directory. Native failures propagate without bootstrap fallback or automatic retry. The caller owns a scratch directory and removes it after the native process exits, including cancellation. When no capable cached updater exists, Harness UI uses its bootstrap downloader for first installation or legacy migration. Bootstrap acquisition uses HTTPS from the repository-owned release location. Download and extracted executable sizes are bounded by the runtime acquisition limit. Only the named executable is copied out of an archive; archive paths and links are not installed. A candidate must report the selected version through `--version` before atomic publication to the version-and-target cache. A cached executable is reusable only when it is a regular executable reporting that version. Failed acquisition leaves no selected candidate and does not replace an existing cache entry.

Managed executables live under the selected data root at `runtimes/managed/<version>/<target>/a13n-envd` (`a13n-envd.exe` on Windows). After Harness UI is upgraded and restarted, its installed client selects the required envd version. A missing required version is acquired on the next explicit preparation or envd execution; another cached release is never selected as a fallback. Existing version directories remain intact. Each managed installation has a `.a13n-envd-version` pin, preventing native self-update from changing the meaning of a version-addressed entry. Runtime status lists target-specific cached versions as file-presence observations, independently from the selected version's installation and verification state.

Cache reuse is version-based selection, not byte-level identity verification. Native acquisition additionally verifies release `SHA256SUMS`; the bootstrap path checks the executable's reported version. Neither treats a checksum from the release source as an independent signature. Harness UI embeds no archive hashes.

The App lazily owns a Local Envd runtime and reuses its stdio Device connection across roots and Runs with the same deployment configuration. A Thread's directory views borrow its single current Session on that Device under [Session binding ownership](04a-devices-and-environment-bindings.md#state-and-connection-ownership). Envd applies the selected grants and network mode to the complete Session worker and its children. Changing Session configuration replaces that binding's Session without changing the daemon cache identity. Unsupported Hosts or failed prerequisites make Sandbox unavailable without Full Control fallback.

Run cleanup releases borrowers; the final release detaches the connection and preserves the Session for later Runs. App shutdown joins/cancels Runs and shuts down its owned local runtimes. Those local daemons are not adopted across Apps. Remote Session descriptors and retained native Shell identity are persisted under the recovery contract; a new local daemon generation cannot recover work from a stopped daemon. The executable cache carries no Thread, Project, root or Environment authority.

## Thread Tools and Project Authority

Model-visible root Thread tools can list and inspect Threads, start or continue another root Thread, and steer an active Run. A message targets another root and follows its existing model selection. It cannot bypass a selected deferred request set. Async child continuation uses the linked `resume_subagent` path so the current parent roster and delegation ceilings remain available. Changing Project requires an explicit authorized Thread configuration operation through the App boundary.

An active message targets the exact process-local root receipt. Recursive self-messaging is rejected.

## Failure Semantics

| Failure                                                           | Outcome                                                                         |
| ----------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Invalid or inaccessible Project root                              | Candidate generation or Run capture fails before native execution               |
| Current directory matches no first root                           | A launch surface receives an unmatched result without creating a Project        |
| Current directory is equally ambiguous                            | A launch surface receives an ambiguous result without choosing arbitrarily      |
| Project removed from accepted generation                          | Existing Thread remains inspectable; next Run requires reassignment             |
| Stale Thread configuration version                                | Patch and admission are rejected without partial changes                        |
| Provider, Host adapter, or required Sandbox isolation unavailable | Run capture or preparation fails; Full Control is not substituted               |
| Current Environment state invalid                                 | Admission fails explicitly                                                      |
| Connection opening or extension entry fails                       | Harness reports Run failure; management outcome publication remains independent |
| Cleanup or state publication fails                                | Failure is reported independently from continuation selection                   |
| Continuation publication conflicts                                | Prior or concurrent continuation remains current                                |

## Invariants

01. Project is the only local-root grouping and root-Thread organization concept; Harness UI defines no Workspace resource.
02. Runs capture the Thread's effective roots from its working directory source. `workspace` is only the first root's mount alias.
03. Current-directory lookup uses only configured first roots and never creates or mutates a Project.
04. Thread metadata and configuration are independent mutable compare-and-select heads.
05. Thread configuration is versioned; working directory follow is independent of sticky resource selections.
06. Omitted patch fields preserve prior Thread state; empty lists disable one complete axis.
07. A Run captures one configuration generation, one Thread version, and one effective working directory bundle.
08. Root and child Threads can change Agent, extension, MCP, Project, and Environment profile selections between Runs.
09. Thread and transcript pagination uses query-bound deterministic keyset cursors; root lists bind their optional Project filter.
10. Every independent Run receives independent Environment executions and fresh Run Extensions.
11. Environment state is isolated by Thread, Environment profile behavior, adapter, and root path.
12. Steering never changes an active Run's captured composition.
13. Destructive Provider lifecycle remains outside ordinary Run cleanup.
14. A selected Skills Capability adds only Environment-routed Skill sources and, unless an exact Host-path-preserving Project mount already covers it, the dedicated user Skill mount; it does not broaden a Project Provider's Host paths.
15. Full Control and Sandbox preserve the same canonical Host path spelling while retaining Direct Local versus Envd-managed restricted Session execution authority.
16. Sandbox failure never falls back to Full Control or disabled isolation.
