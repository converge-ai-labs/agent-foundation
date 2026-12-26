# Resources: what a tenant configures

`resources/` holds what a tenant configures before submitting work: agents, skills, provider resources, models, environment templates, connections, uploads, assets, webhook subscriptions and memories, whose files and mounts [11](11-memory.md) owns. Each kind is one package ([02](02-layout.md#a-resource-package)). This chapter owns their lifecycles, stored shape, validation and the rules they share. The exported contract ([10](10-api.md)) owns exact request and response shapes, [03](03-tenancy.md) owns verbs and credential encryption, and [08](08-providers.md) owns provider definitions, capability flags and runtime handles.

## Two lifecycles

Every resource has one lifecycle, decided by one question: **does a run freeze it?** A run freezes only the content that execution, including recovery, re-reads to define the agent's behavior: its agent revision and the skill and subagent revisions that revision pins. Everything else is live: each use resolves the current row and checks it again, because credentials rotate, endpoints move and policies change.

| Lifecycle         | Shape                                                                    | Kinds                                                                                   | Retirement                                                                                                                                         |
| ----------------- | ------------------------------------------------------------------------ | --------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| Revisioned        | a head plus immutable numbered revisions; the head points at its default | agents, skills                                                                          | `archived_at` on the head, reversed by `unarchive`                                                                                                 |
| Live              | one mutable row with an ETag                                             | provider resources, models, environment templates, connections, subscriptions, memories | `enabled = false` for models, templates and connections; providers may be disabled or deleted when unused; deletion for subscriptions and memories |
| Immutable content | one row over stored bytes                                                | assets                                                                                  | `retired_at`; the content stays readable                                                                                                           |

A consumer that needs a live value to stay fixed copies it where it uses it: a webhook delivery copies its subscription's URL and signing secret ([07](07-facts-and-delivery.md#lifecycle-webhooks)), an environment instance keeps the recipe it was created with ([06](06-environments.md)), and a run freezes its thread's caller headers ([Caller headers](#caller-headers)).

Every mutable row has a `version` that the database advances on each change of a versioned column; state the Service maintains on its own, such as a connection's renewed tokens, is unversioned ([Connections](#connections)). Its ETag and the `If-Match` every conditional route requires are [10](10-api.md#preconditions)'s. Timestamps are for display, never for concurrency.

## Rules every kind follows

- A change is one short transaction: authorize, lock the row, check `If-Match`, act, stamp `updated_by_id`, record the audit event. Work that needs the network, such as a GitHub import, a provider test, tool discovery or an authorization step, runs outside any transaction after authorization; what it depended on is read again under the lock.
- An update that changes nothing keeps the version and records no audit event.
- A resource row of an archived workspace refuses every verb but `read` with `disabled` (details `kind: workspace`), as the workspace itself does ([03](03-tenancy.md#authorization)). A connection's `revoke` is offboarding and stays allowed ([Connections](#connections)).
- Every change records one audit event with action `<kind>.<verb>`, such as `agent.update`, `agent.revision.create`, `model_provider.update` or `connection.authorization.complete`, through the function [03](03-tenancy.md#audit) owns. An update's details name the changed `fields`, never values or credentials.
- References are validated when written, and live references again when used. A failed check is `invalid_argument` naming the field path. A referenced row the caller cannot read is `not_found` and a disabled one is `disabled`, except inside an agent configuration, where a missing, disabled, archived or unusable reference is `invalid_argument` at its field with the referenced `kind` and `id` (a model's key); a missing verb stays `forbidden`.
- Retired rows stay readable. An archived head is listed with `archived_at` and refuses new runs, revisions and pins; a disabled provider resource, model, template or connection is listed and refuses new use. Disabling or removing a credential can fail later execution; it changes no recorded fact and no staged webhook delivery.
- `labels` is a string map of at most 32 entries, keys and values at most 128 characters, on agents, skills and environment templates (and on sessions, threads and runs, [05](05-runs.md)). It is edited through the resource's own `PATCH`; lists filter with up to eight `?label=key:value` selectors, all of which must match.
- Lists are cursor-paged in a stable order ([10](10-api.md#collections)).

## Keys

Only models have a **key**: it matches `^[a-z0-9][a-z0-9.-]{0,127}$`, is unique in its workspace and never changes. A create derives the key from the model's provider type and upstream model name ([models](#models)) unless it passes one, and must pass one when the derived key is taken (`already_exists`). The API addresses a model by key alone: its view carries no ID, and paths, ETags, errors and agent configurations name the key. A model is never deleted, so a key never comes to name another model. Model rows keep an internal ID for foreign keys, such as a usage record's model. Every other resource, skills included, is addressed by its ID and has no key.

## Revisioned heads

Agents and skills share the head and revision shape and one set of helpers in `resources/revisions.py`.

```
<heads>
  id  organization_id  workspace_id  name  description  default_revision_id NULL  labels
  archived_at NULL  version  created_by_id  updated_by_id  created_at  updated_at
  FOREIGN KEY (id, default_revision_id) -> <revisions> (<head>_id, id), deferred

<revisions>
  id  organization_id  workspace_id  <head>_id  number  config  digest  note NULL
  created_by_id  created_at
  UNIQUE (<head>_id, number)
  CHECK (number > 0)
```

- **Creation.** Creating a head creates revision 1 in the same transaction and makes it the default, so a committed head always has a default. The default must be a revision of the same head.
- **Revisions.** A revision is immutable by trigger. `number` increments per head under the head's row lock. `config` is the complete validated configuration, and `digest` is the SHA-256 of its canonical JSON. The head's `version` orders every head mutation, publication included, through its ETag ([data conventions](../data-conventions.md#resource-revisions-and-concurrency)).
- **Publication.** `POST …/revisions` takes the configuration, an optional `note` and `make_default` (default true) and requires `If-Match` on the head. A new revision returns 201 and changes the head's ETag whether or not it becomes the default, and is audited as `<kind>.revision.create` on the head with its `revision_id`. A configuration whose digest equals the head's current default creates nothing, whatever `make_default` says: the request answers 200 with that revision, and the head's version, ETag and audit trail stay unchanged. Both statuses return the current head ETag. With `make_default: false`, any other digest creates a revision that is not the default.
- **In-process Agent publication.** Service exposes the same Agent revision operation inside a caller-owned transaction. It resolves workspace scope and Agent identity, locks the head, enforces authorization, editability and version preconditions, validates the configuration, and writes audit evidence. The caller can publish with `make_default=false` and commit the revision with its own records; rollback removes both. As with HTTP, an equal-to-default configuration returns the current default even when `make_default=false`; repeated publication of a different, non-default configuration creates another revision. The caller owns retry deduplication, aborts its transaction on errors, and holds the Agent lock until it commits or rolls back; it performs no external I/O or long waits while holding that lock.
- **Default.** `set-default` (with `If-Match`) repoints the head at one of its revisions, audited as `<kind>.revision.set_default`; repointing at the current default changes nothing.
- **Reference.** The API addresses a head by its ID; runs and revisions record revision IDs.
- **Archive.** An archived head changes only by `unarchive`: metadata `PATCH`, new revisions and default changes are 409 `conflict` with reason `archived`. A new run naming an archived agent is `disabled`, and a configuration cannot newly pin an archived skill or subagent; a run's override keeps the pins its revision holds without that check.
- **Lists.** Head lists are ordered by ID and filter by `label`, `q` (a case-insensitive substring of name or description, with `%` and `_` taken literally) and `archived` (true: only archived; false: only open; omitted: all). Revision lists are newest first.

## Agents

```
agents            head columns + source  preset_kind NULL  image NULL
                  CHECK (source IN ('custom', 'builtin'))
                  UNIQUE (workspace_id, preset_kind) WHERE source = 'builtin'
agent_revisions   revision columns; config: AgentConfig
```

`AgentConfig` is the agent definition as the Service accepts it:

- `model`: a model key, with `model_settings`, native settings for the model's calling API, and `model_characteristics`, the context characteristics the agent assumes.
- `instructions`.
- `summarize`: false by default; true offers the Harness `summarize` tool for an explicit summary and continuation from fresh context. Each root or child uses its own Agent Revision's selection. The reminder uses `model_characteristics.proactive_context_management_threshold` (default 0.65; null disables reminders, not the tool). Automatic compaction remains independent. Existing configurations that omit the field keep the tool disabled; enabled configurations reserve the `summarize` name against client tools. [Harness context handoff](../a13n-harness/09-context-and-memory.md) owns replacement and restoration semantics.
- `reference_duplicate_images`: opt-in [Harness image references](../a13n-harness/16-input-model-and-output.md#duplicate-image-references). The default `false` is omitted from stored and serialized configuration. Agent revision deltas and `options.overrides` accept explicit `false` to turn off a previously enabled value.
- `background_compaction`: Harness's immutable policy `{enabled: false, blocking_threshold: 0.95}`. Background generation is opt-in for root conversation Threads; inline and asynchronous children compact synchronously. The threshold is greater than zero and at most one. It controls ordinary foreground blocking independently of the common compaction trigger ([05](05-runs.md#background-compaction)).
- `compaction_model`: optional ordinary request Model key for background summaries. Revision validation and effective Run resolution check access, API eligibility and the target's own defaults. A sparse configuration change or Run override inherits the selection when omitted and clears it with `null`. Without a target, ordinary Runs use their primary model and realtime Runs start no new summaries.
- `toolsets`: the built-in toolsets `files`, `shell`, `computer`, `web`, `memory` and `assets`, and one platform toolset per platform group, stored normalized against the catalogue `GET /toolsets` serves. Enabled Web search and scrape select an ordered `backends` route of Web Provider IDs with optional `native` first. `native` settings configure the Model provider’s tool. A disabled operation can store an empty route. Legacy `provider_id` reads as a one-entry Host route. The `computer` toolset defaults off; its describe, observe and input tools retain per-tool permission policy and require a compatible, explicitly authorized [environment mount](06-environments.md#mounts).
- Platform toolsets: `agents`, `models`, `connections`, `skills`, `environment_templates`, `environments`, `providers`, `execution`, `execution_control`, `schedules`, `usage`, `subscriptions`, `egress_credentials`, each default off and marked `platform` in the catalogue. Their tools are the group's operations, keyed by MCP tool name and enabled by default within an enabled group. An `inherit` permission takes the operation's effect default: `allow` for a read, `ask` for a write. The operation list is a package file generated from feature-owned platform tool definitions, independent of route metadata. The fixed Distribution must ship matching definitions and catalog. The pre-0.1 replacement provides no compatibility for old normalized configurations, including disabled selections; developers reauthor affected Agents without aliasing removed operations or enabling their replacements. [Internal platform tools](10-api.md#internal-platform-tools) owns the cutover and invocation contract.
- `skills`: `{skill_id, revision_id}` selections, with one `skill_sync` policy ([Skill materialization](#skill-materialization)). An Agent revision stores the policy; `options.overrides.skill_sync` replaces the whole block for a Run.
- `builtin_skills`: independently selected instance-local instructions; currently `platform-operations`, default empty. Neither platform toolsets nor builtin Skills grant tenant permissions.
- `connection_tools`: `{connection_id, tools, permission, permissions}` selections ([Connections](#connections)).
- `tool_search`: optional ungrouped native discovery or grouped proxy discovery ([Tool discovery](#tool-discovery)).
- `client_tools` and `user_questions` for blocking application tools and `ask_user_question`; `client_tools[].mode: "async"` and `async_user_questions` opt into [external requests](05-runs.md#external-requests).
- `subagents`: one policy `{mode: "async", named: {}, dynamic: {enabled: false}}`. Named entries contain `{agent_id, revision_id, description, context, usage_limits, environment}`. `environment.mode` is `none`, `shared` or `dedicated`; dedicated entries name a `template_id`. Named-only policies may use `mode: "inline"`. Dynamic delegation requires async mode.
- `reviewer`: a model key and its settings for the `review` tool permission.
- `media_understanding`: image, video and audio model keys.
- `plugins`: `{instance_name, plugin_key, config}` selections of installed Harness plugins ([08](08-providers.md#installed-harness-plugins)).
- `output_spec` and `retries`.
- `execution`: sparse defaults for tool execution mode, foreground wait and steering, resolved per leaf with Thread and Run choices at acceptance ([05](05-runs.md#execution-policy)).
- `default_environment_template_id`: referenced, not pinned; it is read when an environment is created from it, never during execution.
- `default_environment_id`: an existing environment in the workspace, mutually exclusive with `default_environment_template_id`. Publication checks caller access; acceptance rechecks the execution principal. It supplies `workspace` only when a non-child thread has no primary mount and never grants access to another principal's private device.
- `private_network_access`: nullable Run default (`deny` or `allow_local`). A null value inherits the Service Run default and a Session override can take precedence. See [Run configuration](05-runs.md#run-configuration).
- `default_session_configuration`: optional initial policy for a new primary Session binding, including workspace credential references. An existing binding keeps its desired configuration. A Run's explicit Session selection replaces that selection for the Run without editing Thread defaults ([Session credentials](06-environments.md#session-credentials)). Omission preserves historical configuration serialization.
- `lazy_environment`: selects [on-demand, parallel warmup, or eager instance preparation](06-environments.md#execution). The default `true` means `on_demand`; `false` means `eager`. A Run may override it through `options.overrides`.
- `memory`: defaults for new sessions' memory settings, snapshotted at first business acceptance unless explicitly configured ([11](11-memory.md#session-selection-and-run-views)). A run override cannot change these defaults.
- `memory_mounts`: default memory mounts `{name, memory_id, access, recall}`, at most 32 with unique names and memories, which a thread takes at its first acceptance ([11](11-memory.md#mounts)). They are referenced, not pinned, and a run's override cannot change them.

Tool permissions live on each selection and compile into one Harness tool-permission table. `AgentConfig.respect_mcp_annotations` defaults to `false` and enables [Harness MCP annotation defaults](../a13n-harness/07-tool-execution.md#tool-permissions-and-review) for inherited MCP tool permissions.

Connection selections validate `connection_id`, `tools`, `permission`, and `permissions`. Unknown fields are ignored during parsing.

`GET /toolsets` owns the default English `display_name` and short `description` for each built-in toolset and tool. Descriptions default to an empty string when omitted. Tool entries also identify their model-facing `model_name` and permission `execution_id`; presentation text is separate from these identities. The response also supplies `discovery_defaults`, the same automatic policy used when Agent configuration omits its fields. The catalogue owns builtin discovery defaults and the mapping from logical toolsets to their runtime sources.

### Run output

Agent revision `config.output_spec` and Run `options.overrides.output_spec` use the same output contract. An Agent without an output spec allows text. A Run with no override inherits the Agent's contract. The existing single JSON Schema and named `variants` forms are unchanged. The `alternatives` form selects one to 32 possible outcomes and cannot be combined with the other forms:

| Alternative                       | Contract                                                                                                                                                                                                 |
| --------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `"text"`                          | Allow ordinary text.                                                                                                                                                                                     |
| Object with `kind: "structured"`  | Validate a final value with the named JSON Schema.                                                                                                                                                       |
| Namespaced string                 | Select a server output handler. `"builtin.finish_silently"` completes with JSON `null`; `"<plugin instance>:<key>"` selects an [enabled plugin contribution](15-app-plugins.md#accepted-run-activation). |
| Object with `kind: "client_tool"` | Declare a name and object parameter `schema`. A valid call waits for a [terminal receipt](05-runs.md#waiting-cancel-and-fork).                                                                           |

Text is allowed only if listed, and appears at most once. Output tool names are distinct. Other bare strings are invalid. `options.overrides.output_spec` replaces the complete contract for the accepted Run; it neither merges alternatives nor edits the Agent revision. A tool output does not publish a chat reply or retract already-streamed text. The caller decides what to publish.

### Tool discovery

`tool_search: {"mode": "native", "sources": {}}` selects ungrouped native tool discovery. `sources` uses the catalogue's discovery defaults and the same `capabilities`, `connections`, `exclude_connections`, and `exclude_platform` source-selection fields as automatic proxy discovery. It accepts no groups, plugin selections, proxy controls, or search strategy settings. Service selects builtin tools by their catalogue execution identities and connection tools by their original source identities, marking only selected local function tools `defer_loading=True`. Source capabilities remain loaded, including their instructions, mounts, and hooks. Plugins keep their authored discovery; external client tools, control tools, and provider-native fallbacks keep their own presentation.

Harness's upstream `ToolSearch()` owns discovery and provider adaptation: supported models use provider-native tool search, others use local `search_tools`. Discovered tools are invoked directly by their existing names through the same permission, approval, credential, dispatch and continuation paths. Service adds no search index, executor, or discovery state store. Discovery controls and definitions are recreated from the current available surface. Named children use their own revision; dynamically spawned children inherit the source policy and apply it only to their selected tools. A Run override replaces the whole block; null or omission retains the revision setting. `groups: {}` selects an empty proxy plan and restores direct Service tool presentation.

Native configurations extend persisted configuration JSON, not database tables. Old configurations retain their meaning. Upgrade Control and all Workers before saving native configurations: older binaries cannot parse the new variant. No backfill or automatic conversion is performed.

The remaining grouped configuration is the existing proxy variant:

`tool_search` selects how already-selected tools reach the model. Each named group has a nonblank `description` of at most 512 characters, `connections` (connection IDs), `plugins` (plugin instance names), `capabilities` (`files`, `shell`, `computer`, `browser`, `web`, `memory`, or `assets`), and `platform_groups` (platform toolset keys such as `agents`, `models`, and `environment_templates`). Group names follow the Harness ToolSearch naming contract. A source belongs to at most one group; connections and plugins must already be selected by this Agent. Builtin and platform selections can remain dormant until their tools become available. There are at most 128 custom groups. Sources outside the groups keep their existing presentation. Files, Terminal and Computer are selected independently. The combined `environment` selector is not accepted.

The legacy `platform: true` selector claims every platform toolset in one group, including currently disabled toolsets. It cannot be combined with `platform_groups` in that group or overlap another group's platform selection. Each key appears at most once across the plan, including within a group. Dynamic children retain only explicit platform groups included in their selected toolsets.

`automatic: {}` selects automatic grouping instead of custom `groups`; the two cannot be combined. Its `capabilities` list defaults to `computer` and `browser`, `connections` defaults to true, and `exclude_platform` defaults to false. Files, Terminal (`shell`), Web, Memory and Asset (`assets`) stay direct unless added to `capabilities`. Service creates one group per selected capability, selected connection with a nonempty tool selection, and platform toolset with enabled tools. `exclude_connections` excludes specific connection IDs; `connections: false` excludes all current and future connections. Connection groups use the prefix pinned in the Agent revision. Raw connections and historical revisions with no prefix use `conn-<24 hex digits>` derived from the Connection ID. Automatic connection groups use native member names without repeating the prefix. Conflicting generated groups fail validation. Their descriptions use the connection display name; capability and platform names match their selectors. New tools follow their source's policy. Existing source permissions and availability still apply. Plugins retain their authored presentation in automatic mode because their capabilities may require native discovery or control semantics; compatible plugins can be selected explicitly in custom groups. Blocks without `automatic` select custom groups, including an empty group map.

Automatic proxy platform groups use their toolset keys as group names. Stop old Workers and drain active Runs and pending approvals targeting the former automatic `platform` group before deploying group-by-toolset discovery: those approvals retain the old target name and cannot resume on the new surface. Explicit custom `platform: true` plans retain their authored group name.

`GET /toolsets` returns `discovery_defaults` and `discovery_sources`: source kind, ID, display name, description and generated group name. The connections and platform categories each have ID `all` and no group name. Their individual connection and platform toolset entries carry generated group names. Optional `connection_ids` selects up to 128 connections in the authorized workspace whose descriptors are included. An unknown or out-of-workspace connection ID returns `404 not_found` for the catalog request. Connection descriptors include the configured default prefix and the ID-based fallback. The catalog uses the prefix as the group name unless it is raw, reserved, or conflicts with another requested descriptor. Console combines this metadata with the Agent selection when displaying sources and converting to custom groups. Console's advanced controls can exclude individual connections without disabling discovery for future connections.

Single-resource reads and reuse of stored configurations that cannot be parsed under the current contract return `409 conflict` with `reason: configuration_unavailable` and the owning resource kind and ID. Agent revision, inbox and Schedule collections retain valid `items` and report incompatible members in `unavailable: [{kind, id, reason: "configuration_unavailable"}]`. Both detailed and compact pages consume these members when advancing their cursor; a page can contain only unavailable members. Session `thread` frames use the same `unavailable` references for incompatible current/last runs and open entries, omit their typed views, and preserve the Thread's run IDs. One incompatible member does not interrupt other threads or sessions in the shared refresh. Authorization and infrastructure errors still fail the operation. Stored data is not rewritten or converted; operators must repair obsolete `environment` discovery selectors before those records can be read in full or reused.

Files, Terminal and Computer select disjoint tool names from the same Environment capability through Harness's partial-source selections; the Environment binds once. Computer also selects the Service-owned handback notification tool from its host capability, without adding it to the Environment provider contract. Browser, Asset and root Memory discovery reference the same concrete capabilities installed for execution. Grouping Memory does not change its context injection, mounts or child-agent availability.

Harness supplies fixed `discover_tools`, `describe_tool`, `call_tool`, `list_tools`, and `list_tool_groups` controls. Selected tools always execute through the proxy; discovery never changes their model-facing schemas. `config.mode` is omitted or `proxy`. Harness owns discovery, full-list pagination, history restoration, and local invocation.

[Grouped ToolSearch discovery](../a13n-harness/07-tool-execution.md#grouped-toolsearch-discovery) exposes large typed Agent and Environment Template inputs through JSON Pointers. Schedule tools accept the [task options](13-schedules.md#management-api) directly. Agent toolset configuration can contain deployment-specific keys. Use `get_toolset_definition` to inspect their constraints.

Connection allowlists, original tool permission identities, Host credentials, caller headers, and per-call dispatch checks remain in force. Platform discovery groups select disjoint tool names from one platform MCP session. Platform tools retain their original read/write permissions. Plugins and local capabilities are constructed once. Group membership does not enable an unavailable optional capability. Ungrouped connections and local tools remain direct, and `client_tools` retain their flat external-call and resume contract.

The plan belongs to the immutable Agent revision. Each inline or async child uses its own revision's plan. A Run override replaces the whole `tool_search` block; omission or null keeps the revision's block, and `groups: {}` disables grouping. Configurations without `tool_search` retain their existing serialized shape and direct behavior.

### Computer tool coordinates

The `computer` toolset is off by default. Agent revisions and per-Run `options.overrides.toolsets.computer` use the same catalog on [realtime](09-runtime.md#realtime-conversations) and [turn-based submissions](05-runs.md). When the toolset is enabled, its `overlay` (`overlay_set`) tool is enabled by default and produces transient annotations without desktop input authority. Disabling the tool or setting its permission to `deny` removes it from the model's tool list.

Service omits the retired `computer.tools.batch` setting when loading persisted configurations for inspection or execution. New configurations and overrides reject it as an unknown tool. Other tool settings and stored records remain unchanged.

Agent `toolsets.computer.config.coordinate_space` selects `pixels` (default) or `normalized_1000`. Service validates and preserves the setting in revisions and toolset overrides and projects it to the Harness dynamic Environment configuration. Historical selections with no setting retain pixel semantics. The Computer toolset catalog publishes the enum for configuration clients; the Environment Provider and template do not choose the model's coordinate convention. [Computer operations](../a13n-harness/08-environment-integration.md#model-facing-coordinate-space) owns conversion and bounds.

### Subagent policy

`subagents` is replaced as a whole by Agent edits and ordinary Run overrides. Omission preserves it; a null Run override inherits it. There is no per-edge patch or removal operation. Service and Console reject the old `subagent_mode` and map-only shape.

`dynamic` accepts `enabled`, `allowed_models`, `default_model` and `default_thinking`. Omitted defaults inherit. Named subagent revisions and dynamic subagents require a non-realtime primary model. A realtime parent enabling dynamic spawning must select a non-realtime default from `allowed_models`. Other parents can also use their own model. A configured default model must be eligible. `default_thinking` uses the selected Model API's existing `thinking` schema, including explicit `false`.

The spawn model takes precedence over the policy default and then the accepted parent's effective model. Thinking takes precedence in this order: spawn value, policy default, parent effective thinking only when the model stays the same, target Model default. An incompatible explicit or policy value fails; it is not clamped. A model switch uses the target's settings and context capabilities, not the parent's provider-specific settings. The snapshot freezes concrete choices in `config.model` and `config.model_settings.thinking`; unspecified Model defaults keep their ordinary live semantics.

[Child Runs](05-runs.md#child-runs) owns derivation, execution, continuation and source archival. Preset identity instructions remain Host guidance and do not become part of a dynamic child's authored instructions.

### Validation

Revision creation, `set-default`, duplication and `POST /agents/validate` apply one validation. It pins every skill and subagent edge whose `revision_id` is omitted to that head's current default, and it reports the first failure as `invalid_argument` with the field path relative to the configuration:

01. Rules the configuration obeys on its own: enabled Web search and scrape have non-empty, unique routes; native-only requires unrestricted domains and an effective `allow` permission; client tool names do not collide with built-in tool names, and their parameter schemas are valid, self-contained JSON Schemas; the `review` permission requires a `reviewer`; an async agent's edges set only `usage_limits.request_limit`.
02. The output schema compiles, and each plugin's installed factory accepts its configuration.
03. Skill and subagent edges name open heads and revisions of those heads, and the pinned skill revisions declare distinct `SKILL.md` names, since the model sees each skill by its name.
04. The model exists, is enabled and is usable by the author. `model_settings` must match the settings schema of the model's calling API (`providers/model_settings.py`, reached through the registry: the schema `GET /provider-types/model` publishes, [08](08-providers.md#provider-type-descriptions)); the reviewer requires a non-realtime calling API, and its `model_settings` is checked against the reviewer model's API as `reviewer.model_settings`.
05. Each media model is usable, uses a non-realtime calling API and declares the matching `{kind}_understanding` capability.
06. Each connection selection passes the connection's own check, and the agent declares no more tool permissions than one agent may have.
07. Each named Host backend is enabled and usable within the Agent’s authority, serves the selected operation and enforces scrape domain restrictions when configured. Native-only routes do not require a Web Provider resource.
08. The default template and every dedicated edge's template are usable.
09. Each default memory mount names a memory of the workspace, at `memory_mounts.{index}.memory_id`. Only authoring checks it; the acceptance that mounts a default checks its memory again.
10. The inline subagent graph does not lead back to the agent itself, nests at most 16 deep and reaches at most 256 revisions.

An author's references need `read`. A run's override (`options.overrides`, [05](05-runs.md#submit-and-accept)) passes the same validation on the configuration it produces, with verb `run` under the run's authority, and is frozen with the same pins. The Agent's default environment template is checked at reservation only when the Run needs it. Credentials are resolved only at execution, where live references are checked again. Pinning direct edges keeps changed defaults from altering recovered execution without copying a second graph.

### Operations

- `POST /agents` `{name, description, labels, config}` creates the head and revision 1.
- `POST /agents/validate` `{config, agent_id?}` needs `write`, applies revision validation and writes nothing: 204, or the same `invalid_argument`. `agent_id` names the agent the configuration would become a revision of, so the graph check sees cycles through it.
- `GET /agents` filters by `label`, `q`, `archived`, `source`, `preset_kind`, and by `skill_id` and `skill_revision_id`, which keep the agents with a revision that pins them.
- `PATCH /agents/{agent}` changes `name`, `description` and `labels`.
- `POST /agents/{agent}/archive` and `/unarchive` take `If-Match`.
- `POST /agents/{agent}/duplicate` `{name, description, labels, revision_id?}` creates a custom head whose revision 1 copies one revision of an unarchived source, validated again. The avatar is not copied.
- Revisions: `POST`, list, get, and `POST …/revisions/{rev}/set-default`, which validates the configuration again.
- `PUT`, `GET` and `DELETE /agents/{agent}/avatar` manage the head's image. Changing it needs `write` on an unarchived custom agent and `If-Match`; reading it needs `read`. The image follows the [image rules](03-tenancy.md#images).

Export and import are Console features: the Console serializes one revision's configuration and imports by creating an agent, whose configuration is [validated](#validation) like any other: every resource it names, pinned revisions included, must belong to the workspace.

### Agent Composer

**Agent Composer** is an ordinary agent with `source = 'builtin'` and `preset_kind = 'composer'`; `GET /agents?source=builtin&preset_kind=composer` finds it. `POST /agent-composer` (needs `write`) creates or refreshes it on demand and returns it:

- Initial preparation selects the first usable model whose upstream name, after its last `/`, matches `composer.models` in preference order, else the workspace's first usable model by key. Without a usable model the first preparation is 409 `model_required`. Later preparation preserves the selected model and default revision, including when that model becomes unavailable; the user selects a replacement explicitly.
- A refresh synchronizes the deployment-owned name and description. Changed protected configuration offers a validated candidate revision with the selected revision's model, model settings and supplemental instructions, plus Composer’s selected environment instance or template, preparation mode and default Session configuration, without changing the default. Official instruction changes take effect through the Worker capability and create no revision. If the selected Composer environment becomes unusable, preparation defers an official candidate that cannot validate that reference. The saved revision remains available for a Run that skips the primary. Repeating preparation does not duplicate an already offered configuration. Unchanged preparation leaves the head version unchanged and emits no update audit event.
- A builtin head refuses metadata and avatar changes and archiving (409 `builtin`). Composer and Finding allow the bounded revision edits below and selection of an existing default revision. Other managed presets, including Memory Organizer, remain read-only. Builtin Agents remain visible and duplicable into custom Agents.

#### Managed preset revision edits

Composer and Finding reuse Agent validation, revision creation, revision reads and `set-default`, with the same workspace `write` authority, original `If-Match`, audit and immutable revision rules. Their editable fields are `model`, the `thinking`, `max_tokens`, `temperature` and `top_p` entries of `model_settings`, and supplemental instructions. Existing model-settings validation still applies. Composer also allows `default_environment_id` (managed or workspace-shared client instance) or `default_environment_template_id`, mutually exclusive and initially unset. Owner-bound external HTTP targets cannot be Composer defaults. Composer also accepts `lazy_environment` and `default_session_configuration` under the ordinary Agent validation rules. All remaining fields are protected.

Revision creation and validation use ordinary complete `config` requests; validation also supplies `agent_id`. `config.instructions` replaces the saved user supplement. Read the selected default and retain the original head ETag before editing. Attempts to change a protected field are `invalid_argument`. There is no preset-specific request payload or instruction field in `AgentConfig`.

The Agent head’s builtin source and Composer or Finding preset kind select official guidance. The Host binds official instructions from the Worker's installed Service package through `BuiltinInstructionsCapability`, independently for each root or inline child Agent. Async children use their own Host. Each attempt, including recovery and waiting continuation, binds the current Worker's official text; revision selection and Run acceptance freeze the user supplement, not that text. Generic Harness execution and `AgentConfig` have no preset-specific composition. The configuration digest covers the saved configuration.

Revision reads expose the current API deployment's read-only `builtin_instructions` for Composer and Finding. This text is neither stored nor included in the digest; it is a preview of current guidance, not a historical execution snapshot. Run configuration reads omit that preview. The actual model request trace records the text used. Duplication and export materialize current official text plus the saved supplement into an independent custom Agent's ordinary `config.instructions`; custom copies receive no builtin instruction capability.

Builtin instructions require no additional database columns or migrations. All saved Composer and Finding instructions are user supplements; there is no legacy complete-instruction format. Deploy API and Worker roles together so both use this interpretation.

Composer enables every platform toolset except `execution_control`, with all selected groups' tools, and the `platform-operations` builtin Skill. Its deployment-owned `tool_search` uses automatic proxy discovery: each enabled platform toolset has its own group and member schemas load on demand. Composer sets `max_results` to 16 so the platform groups fit on one listing page. It uses the independently defined internal platform tools, with Host-managed [Run credentials](03-tenancy.md#run-platform-credentials). Its tools inherit their defaults: reads `allow`, writes `ask` through ordinary Harness review; operation effects come from explicit platform definitions, including read-only validation and connection tests with external effects. The reviewed call contains the actual target, parameters and original resource version. Changed parameters require a new review. Composer enables only the standard file tools `view`, `ls`, `glob` and `grep`; file mutations, shell and Memory remain disabled. It configures resources, manages one-time and recurring Schedules (including manual dispatch), and diagnoses executions. Direct Run control, environment instances, Memory and plugin configuration are outside its preset scope. Schedule tools preserve the durable delegation, creator-only actions and concurrency rules in [13](13-schedules.md#management-api).

Any Agent can select platform tools one by one, and builtin Skills independently. The Host takes selections from the frozen resolved configuration and offers the model only the enabled tools; editing an Agent cannot widen the current Run's tool selection. Selected tools use typed business arguments and existing application use cases. Direct and discovered writes retain the same tool identity and arguments across approval and resume. The fixed Distribution ships platform metadata matching its explicit definitions, grouped by resource. There are no drafts or separate session kinds.

The `providers` group includes connection tests for Model, Environment, Connector and Web Providers. They use the saved configuration and credentials, require Provider `run` permission, and carry a `write` review effect because they contact an external provider, even though they do not change the saved resource. Memory Provider tests remain outside the platform group. [Provider tests](#provider-resources) own the probe result and limits.

Composer also declares the native `configure_provider` client tool for Model, Environment, Connector and Web Providers. Its arguments contain only a proposed action, kind, type, name and complete non-secret configuration; updates also require the previously read provider ID and original ETag. Harness suspends through ordinary pending calls. Console renders a credential card, requires the current user's `write` permission, and saves through the existing Provider create/update APIs. Credential values stay local to the card and its Provider HTTP request; they never enter tool arguments, Run input, tool results or resume payloads. Console returns only `{status: "saved", provider_id}`, `{status: "cancelled"}` before any save attempt, or `{status: "unknown"}` when the user stops after an unconfirmed save, through ordinary batch resume. Browser OAuth continues through existing Console pages.

Provider saving and Run resumption are separate operations, with no new persistence or API coupling. The card does not automatically retry saves; retrying a create with an uncertain outcome or after reloading may create a duplicate. After a confirmed save, the mounted card retains only the safe result and retries only resume. Update conflicts require a fresh proposal with a new read and review, not silent ETag replacement. The generic resume endpoint does not verify Provider business state.

The `usage` group exposes the nine existing usage query owners: scoped summaries and Run pages, overview, Agent/Model/member/Session breakdowns, context usage and model-request metrics. Scoped model totals include `unpriced_requests` just like analytics totals. Recorded USD costs remain known subtotals when pricing is missing; query window, attribution and pagination semantics are unchanged.

The `subscriptions` group exposes list/get/delivery reads and nonsecret update/delete/redeliver writes. All require admin, with both the incoming Actor ceiling and current principal checked; refreshing authority cannot widen an accepted Run. `configure_webhook` privately creates a subscription or replaces its signing key. Creation reveals the key once to the user, who acknowledges saving it before the safe result can resume the Run. Queued deliveries retain their copied target and key.

The `egress_credentials` group contains only four reads: list/get credentials and credential/Environment Session application. `configure_egress_credential` privately creates, updates metadata, rotates, revokes or requests sync through existing HTTP APIs. App-owned credentials retain their operator-write restriction. Hosts are immutable; revocation is final in Service, not at the upstream provider. Saved/sync responses require a follow-up application query; summary counts cover all matching bindings and preserve asynchronous/idle/unknown states.

Both new native client tools use a discriminated nonsecret `request`, existing pending-call/batch-resume lifecycle, current-user permissions and original versions. Private values stay in local form state and the existing HTTP write request; generated signing keys also stay out of query/mutation caches. Results contain only `saved` plus IDs/versions, `cancelled` before sending, or `unknown` after an unconfirmed write. A mounted card sends at most one write; resumption retries only submit the safe result. Reloaded uncertain creates require reconciliation on the resource page. Unsupported clients use resource pages. No new persistence, migration or synchronization mechanism is introduced.

The three new groups default disabled for ordinary Agents and enabled for the current Composer definition. Existing saved configurations retain their frozen selections. Preparing an existing Composer offers a candidate revision without changing its selected default; explicitly select that revision to enable these capabilities. Deploy Control, Worker and Console together before preparing it; older binaries may not parse the new toolset keys.

Composer's short instruction prefers filtered compact discovery and selected detail, follows continuation and omission markers, and submits only intended configuration deltas with the original resource version. Exact query parameters belong to generated tool schemas; the builtin Skill carries only the relevant task examples and reference guidance.

### Builtin operating Skills

`platform-operations` ships in the Worker's installed Service package, separately from workspace Skill resources. `GET /builtin-skills` returns the release-owned names and descriptions as `{items: [{name, description}]}` under ordinary Workspace read authorization. It is admitted to MCP discovery. Entries have no resource ID, revisions, import, archive or edit lifecycle; `AgentConfig.builtin_skills` selects their names independently of `skills` and toolsets.

`GET /builtin-skills/{name}` returns the current Control process's bundled package metadata: name, description, archive root, relative file paths and byte sizes, package SHA-256 digest and compressed byte size. `GET /builtin-skills/{name}/content` downloads that package as ZIP; an optional `package_digest` query requires the current package to match, otherwise it returns `409 conflict` with reason `package_changed`. Both use ordinary Workspace read authorization and return `404 not_found` for unknown names. The JSON detail is admitted to MCP discovery; the binary download is not. These are current deployment reads, not historical revisions: release files and the deployment catalog can change on restart or upgrade. Console opens a read-only file browser at `SKILL.md`, offers Markdown preview, source and ZIP download, and checks the manifest digest when requesting content.

Every Agent selects builtin Skills by name and reads them through read-only Host mounts: `builtin-skills` for package files (`/platform-operations/SKILL.md`) and `builtin-instance` for the deployment catalog (`/catalog.json`). Both use private, read-only package paths and expose no Worker directory. This includes builtin Agents, custom Agents and copies, named children and dynamic snapshots. No primary Environment is required. There is no source selector or `builtin_skill_source`. Workers prepare deployment files once and bind fresh attempt adapters. The selection freezes names, while contents follow the Worker deployment.

Builtin and pinned workspace Skills share one Harness `SkillManager` and `SkillsCapability` per Agent. Standard discovery, catalog instructions, bound path registration, mount-generation checks, `skills_catalog_resolved` and `skill_accessed` events apply to both sources. Selecting a workspace Skill with the same declared name as a selected builtin Skill fails before publication. Only workspace Skills enter user Environment publication, overwrite, cleanup and cache accounting. Builtin Skills never enter that lifecycle. Portable archives remain available through download APIs; old Environment copies are not authoritative and may be removed by explicit workspace cleanup.

Agents read Skills through the existing `DynamicEnvironmentCapability` and file tools; selecting a Skill does not enable tools or override their permissions. Composer enables only `view`, `ls`, `glob` and `grep`. Host mount ceilings allow bounded text reads, stat, list, glob and grep; byte/media access, copy, mutations and process operations are denied. Direct Local confines paths and symlink targets to each mounted root. `builtin-skills` and `builtin-instance` are reserved mount names when the inline graph needs Host Skills. Adding these mounts preserves the user Environment's default selection. Host files are not available inside user shell or container processes.

Only the short Skill catalog is initially instructed; reference text loads on demand. `schemas/agent-config.json` is generated from the shared `AgentConfig` before packaging and ships with the Markdown in the wheel, sdist and image. The Service contract generator and drift check maintain it. The deployment catalog comes from actual Provider registrations, Toolsets and configured plugin keys, without tenant resources or secrets. Process startup prepares both the temporary Host catalog and portable builtin archives once; Attempts reuse them. Portable archives include `instance/catalog.json` with package-relative references, and their digest covers both release files and deployment metadata. Shared mode publishes at `.agents/skills/<name>`; isolated mode uses `.agents/skill-cache/<digest>/<name>`. No schema generation or reference-directory creation occurs during Attempt preparation. Process shutdown removes the Host catalog after active work stops.

Semantic references cover resource lifecycles, replacement/null semantics, versions, errors and execution diagnostics. Exact operation parameters remain the generated MCP schemas. The Skill grants no operation permissions, and Composer does not offer separate schema-description, provider-type-listing, plugin-listing or documentation-search tools. User Skill package editing remains outside this capability.

### Finding Agent

**Finding Agent** is an ordinary builtin Agent with `preset_kind = 'finding'`, distinct from Composer. Custom Agents have no preset kind. `POST /finding-agent` needs `write` and takes no request body. Initial preparation chooses the first usable model by key; no usable model is `model_required`. Later preparation maintains and selects the required platform configuration while preserving the current model, supported model settings and user supplement. A matching revision is reused, including an existing candidate. Analysis acceptance performs this maintenance atomically with accepting the Run; no separate client preparation or expected head version is required. Composer retains its candidate-only update behavior. [Managed preset revision edits](#managed-preset-revision-edits), protection of other fields and duplication apply to both presets.

Deployments update API-serving and Worker roles together before preparing new presets: older builds assume a single builtin Agent. The migration backfills existing builtin heads as Composer; a downgrade preserves Finding Agent heads as custom Agents without promising older builds can execute their configurations.

Finding Agent investigates authorized workspace execution evidence, compares its diagnosis with existing Findings and reviewer feedback for the executed revision, submits unreviewed Findings, and summarizes results and limitations in its final reply ([07](07-facts-and-delivery.md#findings-and-analysis)). Analysis runs use ordinary Session, Thread, Run, usage and interruption lifecycles.

The preset enables these `execution` platform tools with inline execution and `allow` permission:

| Evidence or action                                               | Tools                                                                             |
| ---------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| Run input, output, messages, attempts and executed configuration | `get_run`, `list_run_items`, `list_run_attempts`, `get_run_configuration`         |
| Durable tool executions and retained results                     | `list_tool_executions`, `get_tool_execution_result`                               |
| Trace discovery and inspection                                   | `list_traces`, `search_traces`, `get_trace`, `list_trace_spans`, `get_trace_span` |
| Bounded reads of returned content references                     | `read_content`, `search_content`                                                  |
| Existing Findings, assessments and reviewer notes                | `list_findings`, `get_finding`                                                    |
| Submit an unreviewed Finding                                     | `create_finding`                                                                  |

Finding submission is its only write. It enables no built-in toolset. Platform tools take native typed arguments rather than HTTP request envelopes. Trace reads and finding submission share the application authorization and evidence rules of [07](07-facts-and-delivery.md#findings-and-analysis); the submitted finding's source Run comes from the authenticated invocation. Custom Agents select these tools like any other, with writes defaulting to `ask`.

New generic messages cannot launch the builtin Finding Agent or continue a managed Analysis Thread as chat. Clients start an analysis through `POST /finding-analyses`; custom duplicates remain independent conversational Agents. Previously accepted executions and internal continuations retain their frozen configuration.

## Configuration copies

Environment template, Model, [Schedule](13-schedules.md#management-api) and Skill copies are created in the source workspace. The caller needs `read` on the source, `write` in that workspace and the resource-specific creation permissions. An omitted name defaults to `<name> (copy)` (shortened to fit the name limit); omitted description and labels, where supported, are inherited. A duplicate request creates a new resource each time. Success returns the copy with `201` and its ETag, and records `<kind>.duplicate` against the copy with `source_id` and, for Skills, `source_revision_id`.

## Skills

```
skills            head columns
skill_revisions   revision columns + package_ref; config: SkillManifest
```

A skill revision is a validated package. Its source is `{kind: upload, upload_id}` or `{kind: github, repository, ref?, path, commit?}`:

- **Upload.** The package is a staged upload of the caller's workspace ([Uploads and assets](#uploads-and-assets)).
- **GitHub.** The Service reads a directory of a public repository at `ref` and records the resolved commit. A given `commit` that differs from the resolved one is 409 `commit_mismatch`. The content is staged as the actor's upload, keyed by repository and package digest, so a repeated import reuses it. Every GitHub read (creation, validation or a new revision) spends the caller's [upload budget](#uploads-and-assets) first, and a new revision checks `If-Match` and the head before anything is fetched. Each GitHub request, the archive download included, passes the endpoint policy and is bounded by `control.import_timeout` and each response by `objects.max_bytes`. A repository, ref or path GitHub does not find, or a path without files, is `invalid_argument` on `source`; GitHub's rate limit is `rate_limited`, and any other GitHub failure is `unavailable` with dependency `github`.

The package contract: a zip archive with `SKILL.md` at its root or in its only top-level directory; at most 1000 files, 8 MiB per file, 32 MiB expanded, 256 KiB for `SKILL.md` and 1024 bytes per path; no links and no path escaping the root; `__MACOSX/` entries are ignored. The manifest records the name, description, root, files, size, package digest and size, and the source with its resolved commit.

The model sees a skill by the `name` its pinned revision's `SKILL.md` declares; the head's `name` is display text. A declared name is a portable directory component of at most 255 UTF-8 bytes, excluding separators, `.` and `..`, reserved device names and reserved filename characters. Two skills of a workspace may declare the same name, and a new revision may declare another; only the skill revisions one agent pins must declare distinct names ([validation](#validation)).

- `POST /skills` `{name?, description?, labels, source}` creates the head and revision 1. Name and description default to the manifest's.
- `POST /skills/{skill}/duplicate` `{name?, description?, labels?, revision_id?}` creates an independent head and revision 1 from an unarchived Skill. It uses the source default unless a revision of that Skill is selected. Revision 1 references the same immutable package; publishing a new revision of either head leaves the other unchanged.
- `POST /skills/validate` `{source}` needs `write`, checks a package exactly as creation does and returns the manifest, staging nothing.
- `GET /skills` filters by `label`, `q`, `archived` and `source` (`upload` or `github`, the default revision's source). A skill's representation includes `default_revision {id, number, source}`.
- `PATCH` changes `name`, `description` and `labels`.
- Revisions: `POST` with a source and `If-Match`, list, get, `set-default`, `GET …/revisions/{rev}/content` (the zip) and `GET …/revisions/{rev}/files/{path}` (one file of the package). Both reads serve the bytes as an attachment ([10](10-api.md#representations)).

### Skill catalog policy

Skill package validation freezes the optional `expose-in-instructions` and `triggers` frontmatter fields as `expose_in_instructions` and `triggers` in the manifest. Validate, create, and revision creation share the [Harness frontmatter rules](../a13n-harness/09-context-and-memory.md#catalog-exposure-and-review-triggers). Invalid policy fields return `422 invalid_skill_policy`. The shared 128-trigger bound applies to declared, override, and merged rules, including `tool_group` rules that match prepared Tool Search group membership. Omitted fields do not change an existing manifest's revision digest.

The Agent's optional `skill_policy` sets `instruction_catalog` to `all`, `none`, or `untriggered`; omission respects each Skill's declaration. `gate_mode` defaults to `reject` and also accepts `off` and `reject_and_inline`; `max_inline_bytes` defaults to 8192 and accepts up to 20,000 bytes. `max_blocks_per_skill` defaults to 4 and `max_skills_per_checkpoint` to 8; both accept integers from 1 through 32 and use the Harness gate's circuit breaker and checkpoint budget. A workspace `skills[]` entry may set `expose_in_instructions` or a `trigger_override` alongside its revision pin. `skill_policy.builtin_overrides` applies the same overrides by name to selected builtin Skills. An existing archived Skill pin keeps its identity when only these policy fields change. Omitted policy fields preserve existing Agent revision digests and default catalog behavior.

`control.max_agent_skills` limits the combined workspace and builtin selection to 2,048 by default, with a configurable range of 1 through 10,000. Resolved selections above that limit return `422 invalid_skill_policy` at configuration validation and Run override admission. A previously accepted Agent revision can still run using its frozen configuration after the deployment limit changes.

### Skill materialization

For a conversation root, pinned revision manifests provide the catalog before inference without opening the primary Environment. Shared synchronization and isolated package placement run when that mount opens, before the first operation uses it. An inline child synchronizes its own selection in the parent's shared Environment.

Service loads each missing revision as its verified original ZIP and manifest and passes it to the Environment archive operation. Native sandbox providers receive one archive per skill and extract it inside the sandbox. Service loads and stages archive bodies in bounded batches. Shared publication waits for every candidate to finish staging before it publishes any of the selection's packages. Cache pin creation, existence checks, recency writes, and release use bounded file batches across skills. Shared publication retains selection order; isolated packages publish independently. Preparation stops admitting new work after a failure and waits for already admitted work to settle before returning the error. An uncertain pin-creation batch retains all of its dispatched pins, preventing cleanup from racing late creation. Service publishes only a completely extracted candidate; a failed transfer or extraction cannot publish a partial skill. Shared publication stages all candidates in one directory and removes it after a failure, except after a move whose outcome is unknown. Archive transfer uses the same pinned file scope and directory-publication rules as other materialization operations.

Workspace Skill paths are relative to the working directory on alias `workspace`. Each Agent chooses one `skill_sync` block, independently of its skill selections and its parent Agent's policy:

- `{"mode": "shared", "overwrite": true, "cleanup": false}` is the default. Selected packages publish under `.agents/skills/<name>`. Overwrite replaces the complete selected directory, removing files absent from the selected revision; `overwrite: false` checks selected directories in bounded batches and preserves existing names without fetching their archives. `cleanup: true` removes unselected entries from this shared root, including when the selection is empty. Shared mode performs no cache operations.
- `{"mode": "isolated", "cache_count": 128}` publishes immutable packages under `.agents/skill-cache/<package-digest>/<name>`. The digest identifies the archive bytes, so identical packages share a directory across revisions and distinct versions coexist. A warm package loads without fetching its archive again. `cache_count` is a nonnegative soft package-count budget. Zero disables trimming; a positive budget is raised to at least the number of selected packages for that materialization. The Agent performing materialization applies its budget to that primary Environment's cache.

Mode-specific fields cannot be mixed. Omission uses the Agent's policy; a Run override replaces it as a whole, with the selected mode's defaults for omitted members. Inline children use their own pinned Agent policies. Selecting skills, or shared cleanup with an empty selection, requires a primary Environment. Model-visible catalog paths identify the chosen layout; previous layouts are neither read nor migrated.

Shared mode is last-publication-wins during Agent preparation, not ordered by Run completion. Packages are prepared in private directories, then each selected name is published with an Environment move. Linux and macOS atomically replace nonempty directories on supported filesystems; failure before publication preserves the old destination. Windows uses ordinary remove/rename for an existing directory, accepting a visibility gap and possible missing or partially removed destination if the operation fails. Other unsupported atomic replacement operations fail with the old destination preserved. Cancellation or an unknown provider outcome can leave a published replacement or a staged candidate; preparation fails without deleting a potentially in-flight candidate. Publication is per skill, not atomic across the selection, and separate reads can span versions. Cleanup deliberately removes unselected names even when another active Agent uses them. Independent writers with different selections leave cleanup disabled or coordinate ownership of the shared namespace.

| Scenario                                        | Observable behavior                                                                                                            |
| ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Shared, different names, cleanup disabled       | Names coexist in the same root.                                                                                                |
| Shared, same name and identical package         | Each overwrite republishes equivalent content.                                                                                 |
| Shared, same name and different packages        | The last publication wins; an active reader can observe a later version. Windows accepts the remove/rename gap.                |
| Shared, overwrite disabled                      | An existing name or concurrent publication winner is preserved, even if its package differs from the Agent's selection.        |
| Shared, cleanup enabled                         | Entries outside this Agent's selection are removed; an empty selection clears the shared root, including other Agents' skills. |
| Isolated, identical archive bytes               | Agents and revisions reuse one immutable package directory.                                                                    |
| Isolated, different versions with the same name | Distinct digest directories coexist; each catalog points to its selected package.                                              |
| Mixed shared and isolated policies              | Roots are disjoint; shared overwrite and cleanup leave isolated packages untouched.                                            |

Isolated immutability describes Service publication: packages are not overwritten, and reader pins prevent cache eviction during execution. It does not create per-Agent physical copies or an operating-system read-only boundary; authorized file or shell writes can still mutate these files.

Isolated cache readers hold shared-filesystem pins until execution teardown; eviction skips pinned packages and removes idle packages in least-recently-used order, with bounded work per materialization. Active packages and bounded trimming may exceed the budget. Coordination requires the Environment's coherent no-replace moves and exclusive creation across its clients. Cancellation or an unknown provider mutation outcome retains the candidate and protection needed to avoid racing in-flight operations; crashes may leave pins or eviction gates, which have no timed expiry. Operators quiesce clients before reclaiming abandoned state.

## Provider resources

A provider resource is a tenant-configured backend account: a model provider, an environment provider, a connector provider, a web provider, a memory provider or a browser provider. [08](08-providers.md) owns the definitions its `type` selects.

```
model_providers        (mprov_)
environment_providers  (eprov_)
connector_providers    (cprov_)
web_providers          (wprov_)
memory_providers       (memprov_)
browser_providers      (bprov_)
  id  organization_id  workspace_id  type  name  config  credential NULL  extra_headers
  enabled  version  created_by_id NULL  updated_by_id NULL  created_at  updated_at
  UNIQUE (workspace_id, id)
```

- **Workspace.** A provider belongs to one workspace. Creating or changing one needs `write` there, and using one needs `run` ([03](03-tenancy.md#authorization)). A provider the caller cannot read is `not_found`.
- **Configuration and credential.** `config` and `credential` are validated against the type's schemas; a refusal carries at most five locations with the schema's own messages, never the submitted value. The credential is write-only: encrypted for its row ([03](03-tenancy.md#credential-encryption)), never returned (views show `credential_configured`), replaced whole when present and removed by `null`. A `PATCH` that omits `credential` keeps the stored value, including when `config` changes. Provider `write` authority permits using the retained credential with the new configuration. The updated type's authentication requirements still apply: a configuration that forbids credentials requires removing the stored one, and a configuration that requires a credential refuses its removal.
- **Extra headers.** A model provider may carry up to 32 extra request headers. Values are write-only secrets, each encrypted for its row and header name; views return only `header_names`. `PATCH` edits them per name: a value sets one, `null` removes one, and names left out keep theirs, including when `config` changes. An omitted or empty `extra_headers` object keeps every stored value. Names the Harness definition reserves for transport, authentication or protocol under the updated configuration are refused, and other kinds refuse the field (`invalid_argument` on `extra_headers`). The audit event names the field, never a value.
- **Enabled.** `enabled` is set on create and changed by `PATCH`. A disabled provider row refuses new use with the row kind and ID in the error details; maintenance of environments that already use it continues ([06](06-environments.md)).
- **Type availability.** Reads return `owner_app_id` (null for core) and `availability`: `available`, `app_disabled`, or `unavailable` when the definition is absent. Availability leaves `enabled` unchanged. A disabled App blocks new use with `disabled` and the App ID. The Provider remains readable; a patch limited to disabling the row or removing credentials is allowed under the existing credential contract.
- **Same-workspace references.** Models, environment templates, environments, connections and memories reference their provider by `(workspace_id, provider_id)`, so the database refuses a provider of another workspace.
- **Provider deletion.** Every kind supports `DELETE /{kind}-providers/{id}` with workspace `write` and the current `If-Match`. Deletion locks the provider and rechecks references in its transaction; references refuse deletion with `conflict`, reason `provider_in_use`. Models (including disabled models), connections, retained connector triggers and events, memories, and pending memory namespace purges retain their providers. Clear a Connector Provider's configured webhook before deleting the Provider ([16](16-connector-events.md)). Web providers remain referenced by retained Agent revisions, Run and Inbox overrides, and Schedule invocation configurations. An unused provider is deleted with an audit event, including its local credentials and model OAuth state. No upstream account or native resource is deleted. These operations are admitted to management MCP.
- **Environment provider deletion.** Console uses Provider for all provider categories; Connections are separate MCP or external-account resources. `GET /environment-providers/{id}/references` needs workspace `read` and returns template and environment counts plus at most ten IDs, names and statuses for each category. Disabled templates and retained historical environments count. `DELETE /environment-providers/{id}` needs `write` and the current `If-Match`; it locks the provider and rechecks all references inside the deletion transaction. Any reference refuses deletion with `conflict`, reason `provider_in_use`, and the same bounded reference details. Unused providers are deleted with an audit event; no native target is contacted or deleted. Both operations are admitted to the management MCP surface.
- **Test.** `POST /{kind}-providers/{id}/test` needs `run`. It makes one non-billable probe of the current configuration outside any transaction, bounded by `providers.operation_seconds` and `providers.response_bytes`, and changes nothing. It returns `{provider_id, provider_version, status, message}` with status `succeeded`, `failed` or `unsupported`; the message is fixed text or the provider's classified code, never an upstream body. A model type is probed when its definition has a connection probe; a connector provider runs its own account test; a memory provider lists one page of a namespace no memory owns ([11](11-memory.md#memory-providers)); web types are `unsupported`. Docker, Kubernetes, and Cloudflare environment probes are read-only. Kubernetes lists Pods in the configured namespace, and [Cloudflare](08-providers.md#cloudflare-containers-deployments) reads a reserved Environment identity from the gateway without creating a container. A remote Docker engine the account names passes the endpoint policy first ([08](08-providers.md#outbound-endpoint-policy)): a denied one fails with `provider_endpoint_denied` and a host that does not resolve with `provider_unavailable`, without being dialed; the engine then answers one ping. Nothing is pulled, created or started, and a failure reports only the provider's error code. Billable verification goes through a run and its admission checks, so a test never becomes an unmetered execution path.

Browser providers serve [managed Browsers](14-browsers.md), independently of Environment instances. Retained Browsers, including deleted resource history, keep their provider references. Provider tests do not allocate a Browser and report `unsupported` without a registered non-billable probe.

Environment providers serve [environment templates](#environment-templates) and the managed instances created from them ([06](06-environments.md)); an external envd target is no provider resource. Memory providers serve [record memories](11-memory.md#memory-providers), each owning one namespace of the provider's backend. A connector provider, such as Composio, is configured once per workspace with the platform's API key as its credential; each [connection](#connections) through it binds one external account. `GET /connector-providers/{id}/apps` (`query`, `refresh`, cursor), `…/apps/{app}` and `…/apps/{app}/actions` read its app catalogue with the provider's credential and need `run`; application summaries are paged and searched by the provider, without loading the complete directory or account setup. Each cursor binds the provider ID/version, normalized query and page size; provider order is retained. Application pages and action listings are cached for `providers.discovery_ttl` per provider version; `refresh=true` bypasses the requested application page cache. Application details read the selected app and its filtered authorization configurations on demand. The page cache uses a separate `provider:{type}:app-pages:` namespace; prior full-directory caches expire naturally and are not reused.

A null creator or updater represents system initialization ([09](09-runtime.md#workspace-provisioning)); authenticated API mutations always record their principal.

### Model Provider OAuth

A subscription Model Provider owns workspace-shared authorization, separate from personal Connections and principal credentials. Its `model_provider_oauth` state retains identity, display metadata, encrypted complete credentials and pending attempt, and a one-shot login claim. Encryption binds payloads to Organization, table, column and provider identity. OAuth changes do not increment the Provider version or change its ordinary `credential_configured` flag.

`GET /model-providers/{id}/authorization` requires `read`; `POST …/authorize`, `POST …/authorization/callback` and `DELETE …/authorization` require `write`. Status exposes bounded identity, expiry and pending state. Both providers accept a complete pasted callback without fetching it, consume valid pending attempts before exchange, and fence publication against replacement, disconnect and Provider configuration changes. Authorization, publication and disconnect record credential-free audit events.

#### ChatGPT

`openai_chatgpt` reports `reauthentication_required` when plan usage was not granted. Configuration accepts optional public `client_id` and loopback `redirect_uri`, overriding `providers.chatgpt_client_id` and `providers.chatgpt_redirect_uri`. The default callback is `http://127.0.0.1:1456/auth/callback`. Static credentials, confidential clients and hosted HTTPS callbacks are unsupported. Service returns `manual_callback` for the Console.

The shared [ChatGPT adapter](../a13n-harness/16a-model-authentication.md#sign-in-with-chatgpt) validates callback admission; Pydantic AI exchanges and validates the token response. An interrupted exchange remains claimed until authorization is restarted. Changing the configured client avoids another client's retained hints; `new_registration=true` omits retained account hints while keeping an explicitly configured client.

Worker sources implement the official `load()`/`save()` contract with encrypted complete-set replacement in short transactions. A save compares the last loaded set and client before publication. No database session spans external I/O. The official provider owns expiry refresh, per-instance single-flight and one 401 refresh/replay; multiple Workers can race to spend the same refresh token. ChatGPT does not use the refresh-claim columns. Cached tokens can outlive local disconnect within an active provider.

Inference, refresh and discovery use the Service-owned policy-controlled HTTP client. Authorization-code exchange uses the official flow's fixed OpenAI endpoint and upstream HTTP client; Service model timeouts, response limits and endpoint-policy transport do not wrap that exchange.

Disconnect clears local tokens and claims, retains registration metadata, and leaves remote revocation to ChatGPT settings. `revocation_confirmed` remains null. [Model discovery](#model-provider-discovery) acquires current credentials without freezing them in recipes or Runs.

#### Google AI Plan

`google_ai_plan` accepts an optional approved OAuth client ID and secret as the Model Provider credential. Service encrypts both and returns only credential presence on the Provider resource. A Provider pair takes priority over the deployment pair (`providers.google_ai_plan_client_id` and `providers.google_ai_plan_client_secret`, or the shared `A13N_GOOGLE_AI_PLAN_CLIENT_ID` and `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET` fallback). Replacing or clearing the Provider pair disconnects its grant and fences in-flight sign-in and refresh. `providers.google_ai_plan_redirect_uri` defaults to `http://127.0.0.1:1457/oauth2callback`. Service returns `manual_callback`; missing registration produces a setup diagnostic.

`config.user_agent` controls the inference User-Agent, with `A13N_GOOGLE_AI_PLAN_USER_AGENT` as its deployment fallback. Extra header values stay encrypted per Provider. Service does not use environment-provided header values for workspace Providers, and request and Model-level settings cannot add headers to this provider. Changing inference settings retains the OAuth grant.

Service uses the [Harness Google AI Plan protocol](../a13n-harness/16a-model-authentication.md#google-ai-plan) and its verified subject and DPoP key to bind the account generation. Exchange, refresh and inference run on the Service HTTP policy without holding a database session. A durable claim admits one refresh across Workers. Publication checks the claim; concurrent callers adopt its committed credentials. An ambiguous or abandoned refresh requires new sign-in instead of submitting the same refresh token again. An expired grant or downgraded scope requires reauthentication. An incomplete grant or refresh scope downgrade records the need for fresh consent; a consumed callback cannot be retried. Disconnect clears local state without claiming remote revocation.

### Model Provider Discovery

`GET /model-providers/{id}/models` requires Workspace `read` and Provider `run`, resolves an enabled Provider in that Workspace, and dispatches the registered Harness definition's discovery operation. `supports_model_discovery` in the [type description](08-providers.md#provider-type-descriptions) advertises support to Console, SDK and CLI clients. A definition without the operation returns `invalid_argument` on `provider_id`; authentication and upstream failures return a bounded error, not a public catalog fallback.

The response is a JSON array of `{slug, display_name, characteristics}` choices. Optional `characteristics` contains public model facts or `null` when unknown. Metadata is matched by exact model ID in the definition's declared catalog-channel order, using the last available models.dev catalog first and release-pinned Harness official facts for missing fields. Audio and video choices use the [authoring defaults](#models) for this Provider's definition. Enrichment requests a background catalog refresh when due but never waits for it; catalog unavailability neither removes nor adds account choices. `slug` is the unchanged upstream model name sent in inference, and server order is preserved. This read uses Host-owned authentication, endpoint policy, `providers.model_timeout` and `providers.response_bytes`, with no database session spanning external I/O. It stores no discovered list and changes neither Provider version nor Model configuration. Public catalog references and prices are not inferred from discovery. Creating or editing a Model does not require enumeration or membership in the discovered list.

## Models

Exact Harness facts fill missing characteristics in a public catalog entry; live catalog facts and prices retain priority. Transcription-only IDs are excluded from ordinary catalog Model choices. Realtime catalog entries retain their declared characteristics.

The public catalog and Provider discovery narrow audio and video authoring defaults. They retain a declared modality when at least one applicable ordinary calling API accepts it for the model. Public catalog entries consider the provider definitions available in the Workspace for their catalog channel; discovery considers only the requested Provider's definition. Cloudflare AI Gateway omits audio defaults. OpenRouter audio defaults require an exact ID confirmed by the pinned provider snapshot and exclude dynamic routes.

Create, update, and duplicate retain authored capability declarations. Runtime file admission applies the selected model and adapter's limits.

```
models   (mdl_)
  id  organization_id  workspace_id  provider_id  key  name  description  config  pricing_mode  pricing NULL
  catalog_ref NULL  enabled  version  created_by_id  updated_by_id  created_at  updated_at
  UNIQUE (workspace_id, key)
```

A model is one upstream model served by one model provider of its workspace, addressed by its [key](#keys) (`/models/{key}`). The key defaults to `{provider type}-{config.model_name}`, lowercased, with every run of characters a key cannot hold replaced by `-` and cut to 128 characters, so `openai` serving `anthropic/Claude Opus 5.1` defaults to `openai-anthropic-claude-opus-5.1`. A create may choose another, such as a shorter alias, and must when the default is taken (`already_exists`).

- `config` holds `model_name`, `model_api`, `characteristics` (context window, modalities and understanding capabilities) and `settings`, a native request-defaults object checked against the calling API's settings schema and Provider header authority. `settings` defaults to `{}`. Existing flat `max_tokens`, `temperature`, `top_p`, `extra_body` and `extra_headers` remain accepted and returned; `settings` replaces a same-named flat default whole, including explicit empty objects. `model_api` must be one of the provider type's calling APIs (`invalid_argument` on `config.model_api`).
- `catalog_ref` `{provider, model}` optionally records the catalog model a model started from: a channel ID (`^[a-z0-9][a-z0-9_-]{0,127}$`) and a model ID of 1 to 256 characters. It is provenance for clients, checked for shape only and never resolved, so it may name a model the catalog no longer lists. `PATCH` replaces it when present and removes it with `null`.
- `description` is optional (default empty, maximum 2048 characters) and describes the tasks the Model suits. The [dynamic spawn tool](05-runs.md#child-runs) presents this guidance to the parent Agent. A model may be created disabled.
- A model spends its provider's credential: creating one or changing its `config` needs `write` on the provider, and a disabled provider refuses new models (`disabled`). `PATCH /models/{key}` can replace `provider_id` with an enabled Model Provider in the same workspace. Service checks `write` on that provider and revalidates the resulting configuration against it. The key stays the same. Each execution attempt resolves the current provider during preparation. An in-flight attempt keeps its resolved provider; sealed Runs retain their usage and trace records.
- `POST /models/{key}/duplicate` `{key, name?, description?}` uses the ordinary creation checks and requires a new workspace-unique key. The copy retains the provider, configuration, pricing mode and custom entry, catalog provenance and enabled state.
- A model the caller cannot read is `not_found`. Using a model at execution needs it and its provider enabled and usable under the run's authority.

Execution selects every model of an agent graph by its key, and every call keeps that selection: the agents' own requests and their compaction, the tool reviewer and media understanding alike. Each model call is therefore admitted as, attributed to and priced by the model that selected it, even when another model of the graph names the same upstream model or the provider answers under another model name; its usage record carries the model and a price snapshot ([07](07-facts-and-delivery.md#usage-records)) and keeps the reported names only as information. A call that names no model of the graph is refused, failing the run with `model_call_unknown`.

### Model pricing policy

| `pricing_mode` | Stored `pricing`         | Effective rate                                                                                     |
| -------------- | ------------------------ | -------------------------------------------------------------------------------------------------- |
| `catalog`      | Null                     | Exact [metered channel and upstream model ID](08-providers.md#runtime-pricing-catalog), if present |
| `custom`       | A complete pricing entry | The stored entry's rules; its `provider` and `model` fields are provenance                         |
| `none`         | Null                     | No cost estimate; usage is still counted                                                           |

On create, omission of both fields selects the provider's default. For compatibility, a supplied `pricing` entry without a mode selects `custom`; `pricing: null` without a mode selects `none`. Explicit `custom` requires an entry. Explicit `catalog` and `none` reject a non-null entry.

On patch, omission of both fields preserves the policy. A non-null `pricing` entry without a mode selects `custom`; `pricing: null` requires an explicit mode. Explicit `custom` takes the supplied entry or retains an existing custom entry if `pricing` is omitted; explicit null is invalid. Explicit `catalog` or `none` clears stored pricing and rejects a supplied entry. `pricing_mode` cannot be null. Rebinding a Model preserves its price policy unless the request changes it: catalog prices resolve using the new provider channel, and custom pricing remains the caller's declaration.

A pricing entry exposes its optional context window as `context_window_tokens`. The pricing read endpoints show the current effective entry, independent of the Model's version. Catalog changes leave saved Model fields and its strong ETag unchanged. Ordinary run attempts and background compaction capture one catalog snapshot at planning; later attempts can select newer prices. The source of the quote is `catalog` or `custom` according to the selected policy. Usage already recorded retains its dispatch-time price snapshot. Alpha native Realtime has its own accounting path.

### Image input policy

`config.characteristics.image_input` uses the shared Harness [image input policy](../a13n-harness/16-input-model-and-output.md#request-and-history-filters). Omission enables default image preparation, an object customizes it, and explicit null disables automatic preparation. This is a Model characteristic, not a native request setting or Agent context policy. Each root, independent child and image-understanding Model uses its own policy; auxiliary image calls do not inherit the primary, audio or video Model's policy.

An attempt binds its resolved Model configuration. Later attempts, including recovery, resolve the current Model under the existing live-default lifecycle; image policy adds no separate checkpoint or resource snapshot. This differs from Harness UI's immutable per-Run Model recipe capture.

### Request overrides

Effective settings layer Service defaults, Model defaults, then Agent/reviewer settings. The process setting `providers.auto_prompt_cache` applies to request-model calls, including primary, compaction, reviewer, child, and media-understanding calls. In TOML it accepts a table or scalar; `A13N_PROVIDERS__AUTO_PROMPT_CACHE` accepts a JSON object or scalar string. `default` accepts a Boolean, `5m`, `30m`, `1h`, or `12h` and defaults to `true`. The optional `anthropic` slot accepts a Boolean, `5m`, or `1h`; `openai` accepts a Boolean, `30m`, or `12h`. An omitted or null slot inherits `default`. A scalar sets `default` alone; `all` and `off` alias `true` and `false`, including inside the table or object. Values are strict and unknown fields are invalid.

Anthropic Messages, OpenRouter upstream IDs starting with `anthropic/`, and Bedrock Converse IDs starting with `anthropic.` or containing `.anthropic.` (including ARNs with such an explicit model ID) use the Anthropic slot. OpenAI Responses and Chat Completions, including Azure models using these APIs, use the OpenAI slot. Other routes use `default`.

A resolved `false` or explicit `cache` skips the fallback, as does explicit `anthropic_cache` for Anthropic Messages. Anthropic Messages and OpenRouter Anthropic set `cache` and fill only missing provider block settings for instructions, tool definitions, and messages. On these two APIs, `true` stays `true`, `5m` and `30m` become `5m`, and `1h` and `12h` become `1h`. Other APIs receive the resolved value as `cache`. Pydantic AI owns provider wire behavior, including retention tier selection and promotion of earlier Anthropic breakpoints to keep TTLs non-increasing across tools, instructions, and messages.

For `openai.responses`, the Service default is `openai_store: false`, including existing Models with no authored settings and every primary, compaction, reviewer, child and media-understanding call. It does not apply to other calling APIs merely because they share a settings type. Explicit `true`, `false` or `null` remain authoritative; `null` delegates storage behavior to the upstream. No reasoning effort, summary, service tier or output budget is forced. The baseline is evaluated at execution and does not rewrite saved Models or Agent revisions.

`extra_body` and `extra_headers` are JSON objects, empty by default. Agent and reviewer settings layer over their selected Model's defaults. An omitted object inherits the Model value; an explicit object replaces it whole; `{}` clears it; `null` is invalid. Run `model_settings` still replaces the Agent's entire settings object before Model defaults are applied ([05](05-runs.md#submit-and-accept)). There is no recursive merge or deletion syntax. Revision settings and Run options remain frozen; Model and Provider defaults remain live.

Raw bodies are accepted only for `openai.responses` and `openai.chat_completions`. They override ordinary inference parameters at the native SDK's final shallow body merge, including future parameter values. They cannot replace upstream selection, input, tools, structured output, transport, account state or execution lifecycle. Responses protects the whole `text` and `prompt_cache_options` containers; native verbosity and cache settings remain available. The API's published settings schema lists the protected names. Unknown raw inference fields are intentionally accepted; the Service does not infer the meaning of arbitrary gateway extensions or promise that an upstream accepts them. Effective settings remain bounded to 64 KiB and 16 levels.

Request headers are readable configuration, not secret storage. They follow the Harness's header shape bounds and case-insensitive uniqueness. Authentication and HTTP protocol names, the Provider's custom authentication header, every stored Provider header name, and its configured session-affinity header are reserved. Collisions fail, including when the submitted value is empty; values are never included in override-validation errors. Secrets belong only in the Provider's encrypted credential or extra headers. Clearing Model header defaults does not remove Provider headers or automatic affinity.

Model writes, Agent/reviewer validation and Run overrides use the same API and Provider-aware checks. Each execution attempt rechecks effective settings against the current Model and Provider before opening model clients, including every inline child and media model. An incompatible live change can therefore fail an old revision or resumed Run before any model request.

### Request context forwarding

The [accepted Run context](05-runs.md#request-context) supplies a low-priority business-header layer to model and remote MCP requests. `providers.forward_model_context_headers` and `providers.forward_mcp_context_headers` are deployment switches, both true by default. Each shared model Provider configuration and each MCP Connection configuration also has `forward_context_headers`, using the [Harness environment-backed default](../a13n-harness/13-hosting-contract.md) when omitted. Explicit values take precedence over this default. Model Provider normalization retains explicit values and leaves omitted values inheriting the environment; MCP Connection saves materialize the resolved default in their configuration. Forwarding requires both the category and target switches. Current deployment and resource policy is evaluated for each execution; disabling forwarding leaves the context readable by trusted tools and leaves existing target headers unchanged.

Primary, compaction, reviewer, media-understanding and child model calls receive the context. Effective model request headers override context names case-insensitively. Provider authentication, protocol headers, stored secret headers and automatic affinity remain authoritative. Each MCP connection receives context below its own caller-header map; connection credentials and MCP protocol headers remain authoritative. Clients are attempt-owned and never share Run header defaults across executions.

Only these model and MCP paths forward automatically. URL input loading, fetch, download, browser and shell tools receive no implicit context. Forwarding transports do not follow redirects, preventing business headers from crossing origins. This business context layer is independent of OpenTelemetry propagation.

### Request affinity

A Provider's optional `config.session_affinity_header` is bound at model resolution to the current Harness Thread using the shared [UUID v5 derivation](../a13n-harness/16-input-model-and-output.md#automatic-request-affinity). It is disabled when absent or null. Primary and compaction requests, reviewers, inline and asynchronous children, and media understanding use the calling Thread, not the enclosing Service Session or transient Run. Continuing the same Thread keeps the value; a new child or fork has its own. The value is not persisted and never mutates a shared client. The header name is an operator-selected gateway convention, not a guarantee of upstream routing. Automatic OpenAI prompt-cache keys remain independent.

**Media-understanding defaults.** `GET` and `PUT /media-understanding-defaults` hold the workspace's image, video and audio model keys in `workspaces.settings.media`. `PUT` replaces all three, needs workspace `admin` and `If-Match` on the workspace version, and requires a non-realtime Model declaring `{kind}_understanding`; it records `workspace.media.replace`. At execution an agent's own selection wins and must be usable; an unusable workspace default is skipped with a warning, leaving that media kind without understanding.

## Environment templates

```
environment_templates   (envtpl_)
  id  organization_id  workspace_id  name  description NULL  provider_id  config  enabled  labels
  version  created_by_id NULL  updated_by_id NULL  created_at  updated_at
```

A template is the live configuration managed environments are created from ([06](06-environments.md)). `config` is `{recipe, reclamation, stop_after_seconds, delete_after_seconds}`:

- `recipe` is validated by the provider type's environment schema and stored normalized; errors carry each location and the schema's own message, never the submitted value. The provider must be enabled. Creating a template, or changing its provider or normalized recipe, needs `write` on the provider, whose account the recipe runs on; changing only the idle policy needs `read`. The operator further restricts Docker recipes ([08](08-providers.md#registry)).
- `reclamation` selects explicit instance-scoped idle deletion, preparation deadlines and failed retention ([06](06-environments.md#instance-reclamation-and-debug-holds)). It defaults to null except for Kubernetes, which uses the default reclamation settings. An explicit policy requires destroy support and is copied onto new instances at reservation. The template retains its legacy stop/delete timers for existing instances without a captured policy.
- `stop_after_seconds` (default 1800, 60 to 2592000, null for never) and `delete_after_seconds` (default null, 60 to 31536000) are the idle policy; [06](06-environments.md#idle-policy) owns how it applies.

A template is created enabled. `PATCH` (with `If-Match`) may change `provider_id`, `config`, `name`, `description`, `labels` and `enabled`; a disabled template refuses new environments. How template changes reach instances is [06](06-environments.md#templates-and-instances)'s.

`POST /environment-templates/{template}/duplicate` `{name?, description?, labels?}` retains the provider, recipe, lifecycle configuration and enabled state. The caller needs `write` on the workspace and provider; creation revalidates the recipe against the current provider type.

Automatically provisioned templates have null creator/updater until a user changes them ([09](09-runtime.md#workspace-provisioning)).

## Secret Stores

A Secret Store is a workspace-owned source of external values, registered once and referenced by egress credentials. Its `sstore_` row contains workspace and organization IDs, name, description, type, optional profile, normalized configuration, optional encrypted authentication, enabled state, version, and creation/update evidence. A composite workspace key scopes references. A row takes either workspace-supplied authentication or an operator profile bound to that workspace.

An operator profile binds each eligible workspace to a disjoint native scope. Path-based stores use path subtrees; flat-name stores use dash-delimited name prefixes and reject overlapping workspace bindings under the provider's case rules. Container-based stores (Doppler configs, Bitwarden projects, and 1Password vaults) require distinct explicit native IDs in `workspace_bindings`; the profile's shared configuration omits that container field. Service validates profile configuration and workspace scope rules at startup. See [provider-specific behavior](08-providers.md#secret-store-backends).

Workspace `write` controls creation, updates, and deletion. Type and profile are immutable. `PATCH` and `DELETE` require `If-Match`. A workspace-supplied configuration can change only in the same request as a complete replacement credential. A profile supplies both configuration and authentication, so its row permits only name, description, and enabled changes. Deletion of a referenced store returns `409` with reason `secret_store_in_use`.

Workspace `read` permits list, detail, and discovery of registered type schemas and bound profile names. Reads exclude authentication and profile-owned configuration. Workspace `run` permits a bounded authentication probe outside the transaction; it accesses no selected value and reports only a classified failure. The three reads are admitted to management MCP. Writes and probes are excluded from MCP and Run platform tools.

## Egress credentials

An egress credential supplies a workspace-owned, write-only token to a controlled Envd Session. Workspace `write` manages operator-owned credentials; workspace `run` can select either ownership kind. The workspace is the credential-use trust boundary.

```text
egress_credentials   (ecred_)
  id  organization_id  workspace_id  name  description  app_id NULL  allowed_hosts JSONB
  source  value JSONB NULL  secret_store_id NULL  secret_ref JSONB NULL  external_tag NULL  external_observation_version
  state  credential_version  version  created_by_id  updated_by_id  created_at  updated_at  revoked_at NULL
  UNIQUE (workspace_id, id)
  source IN ('inline', 'external')  state IN ('active', 'revoked')
  credential_version > 0  version > 0
```

`allowed_hosts` is an immutable set of 1–256 normalized exact ASCII DNS names. Both inline and external values must contain 1–8192 UTF-8 bytes without ASCII control characters. An active inline row holds only its encrypted `value`. An active external row holds the same-workspace store ID and an encrypted reference containing the store ID, selector, and random per-reference tag key. Service uses the key to compute an HMAC-SHA256 change tag of the resolved value. A null tag on an active external row records confirmed upstream absence. The credential version advances on transitions to and from absence and on referenced store configuration, authentication, or enablement changes. These versions fence Session reconciliation even if a wakeup is lost. Reads expose `source` and `secret_store_id`, never values, selectors, envelopes, tags, or sentinels.

Create and rotate accept exactly one of `value` or `secret_ref: {store_id, key, field?, version?}`. Create starts at credential version 1. Rotation (`PUT /egress-credentials/{id}/value`) replaces either source with either source and advances `credential_version`. External writes verify the enabled store and selector under workspace authority, resolve the value outside the read session, and commit the reference and initial tag only if the store is still current. The plaintext is discarded. `PATCH` edits name and description without advancing the credential version. `POST /egress-credentials/{id}/revoke` clears all value and reference fields, releases the store reference, records `revoked_at`, and advances the credential version. Revocation is final and rows remain in inventory. Edits, rotation and revocation require `If-Match`.

`POST /egress-credentials/{id}/sync` wakes existing Session owners without resolving a value or changing a version. `POST /egress-credentials/{id}/refresh` requires `write` and no `If-Match`. It freshly resolves an active external value and returns `202` with the resource view; inline and revoked credentials return `409`. A confirmed upstream absence is accepted and clears the tag. New and replacement references still require a resolvable value.

Fresh observations advance a private counter fenced by the previous observation and credential versions and the enabled store version. Only a changed tag advances the credential version and records `egress_credential.refresh`. Concurrent observations of the same value can adopt the committed version; superseded observations that disagree return `409`. Explicit refresh wakes owners even when the ETag and credential version stay unchanged. Session application is asynchronous and reported separately by [Environments](06-environments.md#session-credentials).

`app_id` is immutable; `NULL` denotes operator ownership. An enabled installed App manages only its own inline credentials through the [App SDK](15-app-plugins.md#app-sdk). Operator metadata changes, rotation and revocation of an App-owned credential return `409 app_managed_credential`. Management reads are admitted to MCP. Writes, sync and refresh are excluded from management MCP and Run platform tools. Audit details carry changed field names or the credential version.

## Connector event configuration

[Connector events](16-connector-events.md) extends the existing Provider with encrypted shared webhook configuration. Subscriptions bind exact Connections and provider-defined event types to saved execution targets; accepted events retain immutable snapshots. Provider updates preserve event fields, credential replacement proves the existing project identity, and physical Provider deletion requires [clearing the local callback binding](16-connector-events.md#configuration-and-identity) first.

Connections expose selected tools using the prefix frozen in each `connection_tools` selection. A string on the selection overrides the Connection default; `false` keeps raw names. Omission or `true` inherits the Connection prefix at revision or Run override acceptance. The stored selection marks inherited strings, which yield to explicit Tool Search groups; an explicit string remains local inside a custom group unless it matches the normalized group name. Direct and native discovery use the same flat projected names. Duplicate normalized prefixes in the same namespace fail with `invalid_argument` at `connection_tools.<index>.tool_prefix`. Historical revisions with the field absent execute raw and are not rewritten by unrelated Run overrides.

## Connections

```
connections   (conn_)
  id  organization_id  workspace_id  type  name  config  auth  credential NULL  tokens NULL  expires_at NULL
  client_secret NULL  connector_provider_id NULL  status  failure NULL
  authorization NULL  oauth_state_hash NULL  authorization_expires_at NULL
  operation_id NULL  operation_kind NULL  operation_deadline NULL  last_test NULL
  enabled  archived  version  created_by_id  updated_by_id  created_at  updated_at
  CHECK (auth IN ('none', 'bearer', 'headers', 'oauth', 'account'))
  CHECK (status IN ('pending', 'ready', 'reauthorization_required'))
  CHECK (operation_kind IN ('setup', 'complete', 'refresh', 'revoke'))
  CHECK ((connector_provider_id IS NULL) = (auth <> 'account'))
  CHECK ((type = 'mcp') = (connector_provider_id IS NULL))
  CHECK (status <> 'ready' OR auth = 'none' OR credential IS NOT NULL)
  CHECK (client_secret IS NULL OR auth = 'oauth')
  CHECK ((tokens IS NOT NULL) = (auth = 'oauth' AND credential IS NOT NULL))
  CHECK operation_id, operation_kind and operation_deadline are all set or all NULL
  CHECK authorization, oauth_state_hash and authorization_expires_at are all set or all NULL
  UNIQUE (operation_id), UNIQUE (oauth_state_hash) where set
  tokens, expires_at, the operation columns, failure, the authorization columns and last_test are unversioned
```

A connection binds **one credential** for tools and, for connector apps, event subscriptions:

- `type = 'mcp'` is a Remote MCP server: `config` is `{url, tools?, headers, oauth?, on_error, authority, forward_context_headers}`. `on_error` is `raise` (default) or `skip` and governs startup failure under the [tool-source contract](08-providers.md#tool-sources). Both `on_error` and `authority` are live Connection policies resolved when an Attempt opens its bindings. `authority` governs both [server instructions and model-visible tool definitions](08-providers.md#tool-sources). It defaults to `operator` and can change without changing the credential binding. A Connection set to `user` or `none` uses the local definition gate and is incompatible with explicit Proxy Tool Search groups. Revision validation and Attempt resolution reject those references. `url` passes the endpoint policy ([08](08-providers.md#outbound-endpoint-policy)). `tools` narrows what the connection exposes; without it the connection exposes everything the server lists.
- Any other `type` is a connector app served by `connector_provider_id`, whose provider must have that type: `config` is `{app, actions, setup}`, where `actions` (0 to 128) are the exposed actions. An explicit empty list exposes no tools and supports event-only connections; `setup` is validated by the provider type. The connection binds exactly one external account; two accounts of one app are two connections.

Empty action lists use the existing JSON configuration without a schema migration or backfill. Upgrade all Service readers before creating event-only connections: older versions requiring at least one action cannot read those configurations. Rollback is incompatible with persisted empty action lists; disabling a connection does not remove that configuration.

There is no per-principal credential: anyone with `run` in the workspace can let an agent use a connection's account, so a private account belongs in a personal workspace. Reading a connection needs `read`, and changing one needs `write`. There is no delete: `PATCH {enabled: false}` and `…/revoke` retire a connection.

Connections start with `archived: false`. A writer can archive or restore one with `PATCH {archived: true|false}` and its current ETag. The list applies `archive_view` before pagination: `unarchived` (default), `archived`, or `all`. Archiving affects collection visibility only. Direct reads, enabled state, authorization, agent bindings and event subscriptions keep their existing behavior.

A connection's version, and so its ETag, changes only with what a person configures or authorizes: the configuration, the entered credential, `enabled`, `archived`, and a completed, revoked or lost authorization. Renewed tokens, the outstanding operation, failures, a pending browser flow and test outcomes leave it unchanged.

**Authentication.** `auth` says how the credential is obtained, and `status` is `ready` when the connection can be used, `pending` before its credential exists, and `reauthorization_required` when an operation left no usable credential:

| `auth`    | Credential                                                                                                                        |
| --------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `none`    | none; the connection is `ready` at once                                                                                           |
| `bearer`  | an entered token, presented as `Authorization: Bearer`                                                                            |
| `headers` | entered values for exactly the header names in `config.headers`, bounded like [caller headers](#caller-headers)                   |
| `oauth`   | the OAuth client an MCP server's grant was made to, in `credential`, and the grant's tokens, in `tokens`; obtained by `authorize` |
| `account` | the connector provider's account reference, obtained by `authorize`; the provider keeps and refreshes the external tokens         |

The credential, tokens, client secret and pending flow are encrypted for their row and column ([03](03-tenancy.md#credential-encryption)) and never returned. Entered credentials are replaced whole when present and removed by `null`; views show `credential_configured`. A connection's credential is bound to its identity: changing the server URL, the header names, the OAuth settings, the app or its setup, or `auth` drops the credential and any pending authorization, so another endpoint never inherits a credential. Changing only the name, the tool selection, startup policy, context forwarding or `enabled` keeps it. A credential dropped this way is only cleared, never revoked remotely.

**Header names.** The credential header names in `config.headers`, the MCP server catalogue's `header_names` ([08](08-providers.md#mcp-server-catalogue)) and [caller headers](#caller-headers) follow one rule: a lowercase HTTP token of at most 128 characters that is none of `authorization` (which only a bearer credential sets), `connection`, `content-length`, `content-type`, `accept`, `accept-encoding`, `cookie`, `set-cookie`, `host`, `keep-alive`, `te`, `trailer`, `transfer-encoding` and `upgrade`, and does not start with `proxy-`, `mcp-` or `sec-`.

**OAuth clients.** `config.oauth` is `{client_id?, token_endpoint_auth_method, grant_type, scopes}`:

- Without `client_id`, each authorization registers a public client dynamically. With one, the client is registered in advance, and `GET /connections/redirect-uri` returns the Service's callback, `{server.public_url}/api/v1/connections/callback`, for registering it.
- `token_endpoint_auth_method` is `none`, `client_secret_basic` or `client_secret_post`. A secret method needs `client_id`, and its `client_secret` is write-only (`client_secret_configured`). The secret belongs to the server and client ID: it is dropped when either changes, when the method becomes `none` or when `auth` leaves `oauth`. A new secret drops the credential obtained with the old one; the secret survives revoke and a lost refresh. Authorizing without it is 409 `client_secret_missing`.
- `grant_type = client_credentials` needs a secret method. It is a machine credential that serves every run of the workspace, the same exposure as a bearer token. `authorize` obtains the token without a browser as the connection's single operation and returns `{redirect_url: null, expires_at: null}`. Renewal requests a new token; a failed renewal needs `authorize` again.

**Authorization.** `POST …/authorize` `{return_url?}` needs `write` on the connection and `If-Match`, because the resulting credential serves every run of the workspace. `return_url` must be a page on the origin of `server.public_url` or exactly one of `providers.return_urls` (`invalid_argument` otherwise).

- For `oauth` with the authorization-code grant, the Service discovers the authorization server, registers a client when none is configured, and stores the hash of a random one-use `state` with the encrypted pending flow (PKCE verifier, client, initiator, return URL and browser binding) and its expiry, `authorization_expires_at`, after `providers.flow_seconds`. It returns `{redirect_url, expires_at}`. An authorization-server failure is 503 `unavailable` with dependency `oauth` and a safe `reason` code, `authorization_server_denied` when the endpoint policy refuses the server.
- For `account`, starting the provider's hosted setup is the connection's single operation. The pending flow stores the account reference and provider-resolved `expected_metadata` snapshot the setup created ([Harness Provider contract](../a13n-harness/22-provider-subsystem.md#connector-setup-identity)) and expires at the sooner of `providers.flow_seconds` and the provider's own expiry. A setup failure is 503 `unavailable` with dependency `connector:{type}` and a safe `reason`.
- An MCP connection whose `auth` is not `oauth` is 409 `no_browser_authorization`.
- A browser flow (the authorization-code grant or a connector account setup) requires a login session (`forbidden` for an API key, [03](03-tenancy.md#authorization)), so an API-key client never hands a third party an authorization URL. The flow is bound to that browser: the response sets the cookie `__Secure-a13n_flow_{connection_id}` (`HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/api/v1/connections/callback`, `Max-Age` of `providers.flow_seconds`; over plain HTTP `a13n_flow_{connection_id}` without `Secure`, [03](03-tenancy.md#authentication)), and the flow keeps only the hash of its random value. An API key may start only a flow without a browser, the client-credentials grant.
- A new flow replaces any pending one, and the view's `authorization_pending` holds until `authorization_expires_at`. Starting an OAuth browser flow replaces only the pending flow and a completion of it in progress; an outstanding refresh or revocation continues, and the current credential stays usable until a completed flow replaces it. Completing a flow while a refresh is outstanding ends that refresh as lost: `failure` becomes `{reason: outcome_unknown, code: superseded}` and the completed flow's credential replaces the old one; a possibly rotated refresh token is never presented again.

The public callback `GET /api/v1/connections/callback` is authenticated by `state` and the flow's cookie. Its attempts are rate-limited per client address ([03](03-tenancy.md#authentication)). An unknown, used or replaced `state` is `invalid_argument` on `state`. The callback completes the flow once as the connection's single operation, for the principal who started it, who must still hold `write`. The OAuth path checks the issuer and exchanges the code; the account path inspects only the account the setup created, by its stored reference, and ignores account identifiers the browser sends. Before granting account authority, the Service requires ready status and an exact match for every captured metadata predicate; a missing, null or different value fails with `account_metadata_mismatch`. These failures clear the pending flow without replacing an existing credential. A duplicate callback joins the completion in progress. An expired flow (`authorization_expired`), a callback without the flow's cookie (`browser_mismatch`), an initiator who lost `write`, and a refused or failed flow record `failure` and clear the pending flow. The callback answers `{connection_id, status, error}` as JSON, or redirects (303) to the return URL with those values as query parameters. `error` is a code of at most 64 ASCII letters, digits and underscores; any other browser- or provider-supplied value becomes `failed`. Responses delete the flow cookie and carry `Cache-Control: no-store` and `Referrer-Policy: no-referrer`.

A completed authorization that replaces a credential revokes the replaced OAuth grant or connector account remotely as a best effort, bounded by `providers.operation_seconds`; a failure there changes nothing. A replaced grant issued to the same client (the same issuer and `client_id`) is not revoked, since revoking it can end the new grant too.

`POST …/revoke` (`write`, `If-Match`) clears the credential, any pending flow and any outstanding operation at once and sets `pending`. For an `oauth` or `account` connection that holds a credential and whose remote side offers revocation, a disabled connection and one in an archived workspace included (revoking is offboarding), it then asks the remote side to end the credential as the connection's single operation; a connector connection whose provider is disabled or not usable is only cleared (`skipped`). It answers the connection with `remote_revocation`: `revoked`, `failed` (details in `failure`) or `skipped` (nothing to end remotely). A connection with `auth = 'none'` is 409 `no_credential`. Starting an authorization is audited as `connection.authorize`, its completion as `connection.authorization.complete` for the initiator, and revoke as `connection.revoke` with `{remote}`.

**Single operation.** A connection has at most one outstanding remote operation (`setup`, `complete`, `refresh` or `revoke`), claimed under the row lock before its request is sent: the claim records a new `connop_` `operation_id`, `operation_kind` and a deadline of twice `providers.operation_seconds`. Only the claimant sends the request. Sending it and publishing its result are shielded from the caller's cancellation and bounded by `providers.operation_seconds`, so only a timeout or a crash leaves an outcome unknown, and only a claim that is still current publishes. A renewal that finds an operation outstanding waits for it outside the database, bounded by its deadline, and then reads its outcome; a duplicate callback joins the completion. A connector account setup, a client-credentials authorization, a completing callback, revoke and a change of identity end the outstanding operation, and an OAuth browser flow ends only a completion in progress; an ended operation's late result changes nothing and its caller gets 409 `superseded`. `failure` records the last failed operation: `{operation_id, operation_kind, reason, code}`, where `reason` is `rejected` or `outcome_unknown` and `code` is a safe classified code.

An operation that may have been sent but has no result is never repeated. An operation past its deadline fails as `outcome_unknown` with code `deadline_exceeded`, audited as `connection.operation.expire` without an actor: before a renewal reads the grant, and in the `recover_connection_operations` sweep ([09](09-runtime.md#sweeps)). A failed setup or completion clears the pending flow. A failed refresh clears the credential and sets `reauthorization_required` only when its outcome is unknown, the server refused the grant (`invalid_grant`) or the client is a client-credentials client; any other refusal keeps the credential and records `failure`, and a later use renews again. A token request that never left the Service, refused by the endpoint policy (`token_endpoint_denied`) or failing while waiting for or making a connection (`token_endpoint_unreachable`), has a known outcome and keeps the credential; the token client's connection and pool timeouts are a fifth of `providers.operation_seconds`, so that failure arrives before the operation's bound. Occasional reauthorization after a crash is preferred to presenting a possibly revoked refresh token ([RFC 9700](https://www.rfc-editor.org/rfc/rfc9700.html#name-refresh-token-protection)).

**Use.** An MCP connection presents its credential on every request. An OAuth access token within 60 seconds of expiry is renewed on use as the connection's `refresh` operation, with the refresh token or, for a client-credentials client, by asking again; concurrent users wait for its result, and a cancelled caller never loses the renewed credential. A renewal the server fails is 503 `unavailable` with dependency `oauth` and a safe `reason`; a use without a grant is 409 `reauthorization_required`. At execution a run resolves each selected connection under its authority: the connection must be enabled and `ready`, and a connector's provider enabled and usable. An MCP client loads and refreshes grants for the Connection version used to prepare its endpoint. Before every tool call, including each SDK-driven MCP continuation round, the connection must still be enabled, `ready`, and at the resolved version, and the call must pass the run's dispatch check ([09](09-runtime.md#extension-points)); otherwise the call is never sent.

**Tools and discovery.** `GET …/tools` and `POST …/test` need `run`, because discovery presents the credential.

- Discovery reads up to the Harness bound of 2048 tools. Explicit allowlists (`config.tools`, `config.actions`, `ConnectionSelection.tools` and `ConnectionSelection.permissions`) remain bounded to 128 tools. At execution, a connection exposed directly to a model stays within `MAX_TOOLS` (128), while a connection covered by an Agent's [tool discovery](#tool-discovery) (explicit proxy groups, automatic proxy discovery or native discovery) allows up to `DISCOVERY_MAX_TOOLS` (2048) tools on that Agent. Each root or inline child Agent applies its own Tool Search coverage independently; exceeding the applicable bound fails the run with `connection_tools_exceeded`.
- `GET …/tools` returns cached tools when present (Redis, `providers.discovery_ttl`, keyed by connection version) and otherwise discovers them; a failure is `unavailable` with dependency `connection:{type}`. Renewed OAuth tokens keep the cached tools, since they leave the version unchanged. Before an account is bound, a connector connection lists the app's catalogue, and its test fails.
- `test` always discovers with the current configuration and credential and returns `{connection_id, connection_version, status, message, tested_at, tools}`; a failure is `status: failed` with a safe message, not an HTTP error. It records `last_test {connection_version, status, message, tested_at}` without changing the version, and an outcome for an older version never replaces a newer one. Tests are not audited.
- Tools report `name`, `description`, `input_schema`, `output_schema` and `annotations` as the server or app declares them. Annotations are hints shown to people, never permissions.

**Selections.** An agent's `connection_tools` entry names an enabled connection of its workspace. `tools` must be a subset of what the connection exposes; `permission` applies to every tool without its own entry in `permissions`, whose keys must be selected tools. Explicit [tool discovery groups](#tool-discovery) select proxy presentation; other connections are direct. At execution, selected tools the connection no longer exposes are dropped.

The Remote MCP servers suggested for new connections are a catalogue that only prefills a connection ([08](08-providers.md#mcp-server-catalogue)).

### Caller headers

`threads.mcp_headers` maps connection IDs to header name/value pairs. It is how a caller tells its MCP server which conversation a tool call belongs to, so it belongs to the thread, not to individual messages. It is set when the thread is created and edited with `PATCH /threads/{thread}` under the thread's `If-Match`; acceptance freezes the current map into the run, so an edit affects later runs only. The run view never shows the frozen map.

The map is validated when written:

- It names at most 32 connections, and every key is an enabled `mcp` connection of the thread's workspace.
- Names are stored lower-case, unique ignoring case, and follow the [header-name rule](#connections); `authorization` is refused.
- Each connection has at most 32 headers, values of at most 4096 printable ASCII characters, and at most 8192 bytes in total; the whole map holds at most 16384 bytes.
- A name colliding with the connection's own credential header names is refused, and the collision is checked again when a run resolves the connection.

There is no per-connection allow list and no check against an agent revision, because different messages of one thread may select different agents. A child thread copies its parent run's frozen map; a fork copies its origin thread's map. Context is not a tool grant: a call still needs a connection its agent selects and passes the ordinary checks, and only the entry for that exact connection is sent, through the Service's isolated Host-owned authenticated HTTP transport. An exact Connection/definition/caller binding lazily owns one entered MCP client for the worker attempt, not a cross-worker Thread pool. Values are plain context, stored and returned with the thread, never credentials. This per-connection map takes no part in steer compatibility. Run request context has its own [compatibility rule](05-runs.md#request-context).

## Uploads and assets

`POST /uploads` stages bytes: a multipart `file` with a required `Idempotency-Key`, needing `write`. The file size is at most the smaller of `objects.upload_bytes` (8 MiB by default) and `objects.max_bytes`. The multipart body has its own [ingress budget](09-runtime.md#http-ingress-and-escaping-failures).

Stored bytes are never reclaimed, so each principal has one **upload budget** of `objects.upload_limit` requests per `objects.upload_window_seconds`, spent by every upload, every stored image ([03](03-tenancy.md#images)) and every [GitHub read](#skills); an exhausted budget is `rate_limited`.

```
uploads   (upl_)
  id  organization_id  workspace_id  created_by_id  request_key
  filename  content_type  size  digest  created_at
  UNIQUE (workspace_id, created_by_id, request_key)
  CHECK (size >= 0)
```

- A new request key returns 201 with a new random upload ID. Its bytes land under `orgs/{org}/uploads/{upload}` ([07](07-facts-and-delivery.md#objects)) and the row is written after them, so an upload ID always names finished bytes. An upload resolves only through its row and only in its own workspace, so a handle never names an arbitrary object key. Rows are immutable and staged uploads are not reclaimed.
- The row is the request key's evidence. The same key with the same bytes, filename and content type returns 200 with the same upload; anything else is 409 `idempotency_key_reused` ([10](10-api.md#idempotency)). Concurrent requests with one key can each store bytes; the unique constraint admits one row, and the others answer from it as a replay.

```
assets   (ast_)
  id  organization_id  workspace_id  name  content_type  size  digest  content_ref
  source NULL  retired_at NULL  version  created_by_id  created_at  updated_at
  UNIQUE (workspace_id, content_ref)
  CHECK (size >= 0)
```

An asset is immutable content with metadata. `POST /assets {upload_id, name}` returns 201 with the new asset, or 200 when the same upload and name already made one; the same upload with another name is 409 `upload_in_use`. The built-in `publish_asset` tool reads `path` on the requested `alias` (the default mount when omitted), reports the effective alias and publishes the file under the run's authority, with `source = {run_id, run_attempt_id, tool_call_id}`. Inbox entries and run outputs reference assets by ID; new input naming a retired asset, or one of another workspace, is `invalid_argument` (field `content.{index}.asset_id` of the part naming it, reason `not_usable`, with the asset's `kind` and `id`). How a message's asset reaches the model is [05](05-runs.md#how-files-reach-the-model). `POST /assets/{asset}/retire` requires `write` and `If-Match`. It idempotently returns 200 with the retired Asset and its ETag. The resource and its content remain readable; the content is served as an attachment ([10](10-api.md#representations)).

`GET /assets` requires workspace `read`. It lists assets in ID order by default. `order=newest` orders by descending creation time, then descending ID. `query` matches a case-insensitive literal substring of the asset name; `created_by_id` selects an exact principal; `source_kind` selects `user_upload` (no run provenance) or `agent_run`; `status` selects `active`, `retired`, or `all` (default). Filters combine with AND and apply before pagination. `total_count` counts matching assets across all pages. A listed asset includes `creator_name` and, when its source Run resolves in the workspace, `thread_id` and `session_id`; otherwise both IDs are null.

`GET /storage` requires workspace `read`. It reports `active_bytes`, `retired_bytes`, and `staged_upload_bytes`, with `total_bytes` equal to their sum. `by_creator` contains the same totals per recorded principal, with `created_by_id` and `creator_name`. Workspace readers can see creator names and totals for principals with tracked files in that workspace. Asset bytes are attributed to the asset creator; staged bytes to the upload creator. An upload counts as staged until an asset references its object key, regardless of other uses of that upload. Retired assets retain their references. Totals cover tracked rows in the workspace; they exclude untracked objects and other object types.

## Periodic budgets

A budget is a versioned Workspace resource for one `workspace`, `agent`, or `service_account` target. Each target has at most one budget for each `(period, metric)` pair. Agent targets belong to the Workspace; Service Account targets are home-scoped to it. New budgets require active targets. Existing budgets remain manageable when their targets are archived or disabled. Scope, target, and metric are immutable.

- `period` is `day` or `month`. The reset uses an IANA `timezone` accepted by both Service and PostgreSQL (default `UTC`). `reset_hour` is 0–23 (default 0). Monthly `reset_day` is 1–28 (default 1); daily budgets omit it.
- `metric` is `usd` or `tokens`. The positive `limit_amount` has up to six decimal places and at most 14 whole digits; token limits are integers. `warning_percent` is 1–99 (default 80); `null` turns off early warning. `enabled` defaults to true; `mode` is `notify` or `block`.
- Workspace administrators create, update, delete, and manually reset budgets. Update, delete, and reset require the current strong `If-Match` version. Each mutation records its actor and action (`budget.create`, `budget.update`, `budget.delete`, `budget.reset`) in the audit log.
- Creation seeds the current window from existing usage. Changing the reset schedule reseeds the current window, honoring the last manual reset. Manual reset begins a fresh counter and re-arms alerts without changing the schedule or historical usage. Disabled budgets keep counting but do not alert or block. Deleting a budget removes the corresponding projection and alert records.

[Accounting and threshold deliveries](07-facts-and-delivery.md#periodic-budget-accounting) and [execution enforcement](05-runs.md#periodic-budget-enforcement) use the same active window.

## Subscriptions

```
subscriptions   (sub_)
  id  organization_id  workspace_id  name  url  signing_secret  kinds  filter  enabled
  version  created_by_id  updated_by_id  created_at  updated_at
  CHECK (kinds is a non-empty array)
```

A subscription is a webhook. `kinds` lists the lifecycle kinds it wants, any of `run.accepted`, `run.running`, `run.waiting`, `run.completed`, `run.failed`, `run.cancelled`, `run_attempt.leased`, `run_attempt.running`, `run_attempt.succeeded`, `run_attempt.yielded`, `run_attempt.failed` and `run_attempt.cancelled`, plus the Schedule and Occurrence kinds defined in [13](13-schedules.md#lifecycle-webhooks); `filter` optionally narrows by `agent_id`, `session_id`, `thread_id` and `schedule_id`. Filters combine with AND; an event without a specified identity does not match. Schedule filters also match Run/Attempt provenance, including child Threads, but not independent Threads or forks. Schedule events use the current invocation Agent; Occurrence events use the snapshotted invocation Agent.

- Every operation needs workspace `admin`. A workspace holds at most `control.subscriptions` subscriptions; more are 409 `subscription_limit`.
- `url` passes the endpoint policy when written.
- The signing secret is a [Standard Webhooks](07-facts-and-delivery.md#lifecycle-webhooks) secret: `whsec_` and the standard base64 of 24 to 64 bytes. When absent it is generated from 32 random bytes, encrypted, and returned only in the create response. A supplied secret of any other shape is `invalid_argument` on create and `PATCH`. `PATCH` may replace it, which never returns it. Subscriptions created before this format must be re-keyed, by an admin `PATCH` with a new `whsec_…` secret or by recreating them; there is no conversion. Deliveries already queued with such a secret are not recoverable ([07](07-facts-and-delivery.md#lifecycle-webhooks)).
- `PATCH` and `DELETE` require `If-Match`. Updates affect later deliveries; deletion also removes the subscription's pending deliveries in the same transaction. [Lifecycle webhooks](07-facts-and-delivery.md#lifecycle-webhooks) owns delivery lookup, retries and cancellation boundaries.

## Bounded resource discovery

The [bounded read contract](10-api.md#bounded-read-representations) applies to the optional compact and section reads below. The original detailed endpoints remain available.

- Agent revision summaries retain revision and Agent IDs, number, digest, creation time, default-revision status, note preview, model, enabled toolset names and counts of selected connections, Skills and subagents. Revision detail accepts `section=all` or a declared AgentConfig field. `/agents/{agent}/revisions/{revision}/compare` takes `base_revision_id` and an optional section, returning a versioned unified diff. Both revisions must belong to the authorized Agent. Summaries, sections and diffs cannot replace the whole AgentConfig in a revision write.
- `/toolsets/index`, `/connections/{connection}/tools/index` and `/connector-providers/{provider}/apps/{app}/actions/index` accept a case-insensitive substring `query` over complete names/descriptions, `limit` and `cursor`. Entries carry exact names, short descriptions with truncation flags, and available provider versions. Toolset entries additionally report tool and deployment-supported-tool counts. Indexes omit schemas and do not infer account availability.
- Their sibling `/definitions` routes take one to five unique repeated `name` values. `items` contain complete selected definitions, `missing` identifies unknown names, and `oversized` contains name, version, character size and instructions for a single-name fragment read through the same endpoint. A definition is either complete or an explicit reference; schemas are never silently shortened. Toolset definitions preserve configuration schemas and tool configuration semantics; connection tools and connector actions preserve invocation schemas, annotations and provider versions.

### Vercel environment account choices

`POST /environment-provider-options/vercel` requires workspace `write` authority. It accepts an unsaved `api_key`, optional `team_id` and pagination `cursor`. Without a team it lists accessible teams; with a team it lists that team's projects. Responses contain only choice IDs, names and the next cursor. The endpoint is explicitly admitted to MCP. It does not save credentials, allocate sandboxes or return vendor error bodies. Requests have bounded time and response size, and use the deployment's endpoint policy.
