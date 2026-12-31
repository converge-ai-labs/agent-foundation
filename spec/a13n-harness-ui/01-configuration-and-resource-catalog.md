# Configuration Sources and Resources

## Design Position

Harness UI uses a small multi-file configuration tree so people can configure and inspect the CLI with an ordinary editor or another agent. Files own desired Models, configured extensions, MCP servers, Agents, local Markdown subagents, Projects, Devices and global defaults. The separately managed [Content Plugin catalog](01b-content-plugin-repositories.md) contributes editable fallback Markdown subagents and Skill sources. SQLite records accepted-generation indexes and mutable Thread selections but never becomes a competing editable resource source.

A stable valid read of the configuration tree plus usable optional Content Plugin sources produces one accepted configuration generation. A malformed, incomplete, or changing primary configuration tree leaves the previous accepted generation active during live reload. At startup, a nonexistent Agent Model or effective reviewer Model reference is fatal even if a previous accepted generation exists. The application logs the source file, field, and missing Model ID and does not substitute a Model or skip permission policy. Other invalid startup candidates retain the diagnostic/repair flow. Invalid optional plugin content is skipped with diagnostics under the [Content Plugin loading contract](01b-content-plugin-repositories.md#configuration-integration). Unusable Agent Capability selections are skipped with warnings under the [Capability catalog contract](01a-extension-discovery-and-management.md#capability-catalog), without rejecting the generation or rewriting source files. Existing Threads retain their sticky resource IDs, but each later Run resolves those IDs from the current accepted generation.

[Devices and Environment Bindings](04a-devices-and-environment-bindings.md) owns Device definitions and Project/Thread directory bindings. They use the same accepted-generation rules; connection status stays process-local and credentials use references rather than literal values.

[Web provider accounts](02-agent-composition-and-snapshots.md#web-provider-accounts) are reusable file-defined search/scrape recipes in `web_providers/`. They use the same accepted-generation and source-mutation rules; their credential fields contain environment or saved-key references, never resolved values.

## Configuration Tree

An explicit `--config <path>` selects the root YAML. Otherwise Harness UI selects `~/.a13n-harness-ui/a13n-harness-ui.yaml`. The root file's parent owns fixed immediate resource directories:

```text
~/.a13n-harness-ui/
  a13n-harness-ui.yaml
  AGENTS.md
  models/
    <resource>.yaml
  subscription_groups/
    <resource>.yaml
  web_providers/
    <resource>.yaml
  extensions/
    <resource>.yaml
  mcp/
    <resource>.yaml
    <servers>.json
  agents/
    <resource>.yaml
  acp_agents/
    <resource>.yaml
  subagents/
    <resource>.md
  projects/
    <resource>.yaml
  devices/
    <resource>.yaml
```

Each resource file defines one resource except MCP files, which also accept a multi-server `mcpServers` object under [MCP Servers](02-agent-composition-and-snapshots.md#mcp-servers). Harness UI scans immediate lower-case `.yaml` files in the YAML directories, additionally `.json` files in `mcp/`, and immediate non-README `.md` files in `subagents/`. A physical MCP file has one source digest and zero or more indexed resource IDs; each server has its own resource index entry pointing to that file. JSON rejects duplicate keys, non-finite numbers, comments, trailing commas, and non-object documents; source size, nesting, and node limits are bounded as for YAML. Local Markdown subagents override an installed Content Plugin contribution with the same ID; plugin-to-plugin duplicates use deterministic precedence with diagnostics. It does not recurse, follow a symlinked directory, follow file symlinks, walk parent directories, process YAML includes, or discover ambient product configuration as a live layer.

The optional `AGENTS.md` beside the root YAML is global user-role guidance. Its exact UTF-8 content participates in the accepted generation fingerprint and source digest, under the same stable regular-file read and size limits as other primary sources. Edits and removal take effect on later accepted generations; captured Runs remain immutable. `RULES.md` and `AGENTS.override.md` are not instruction sources. Harness UI does not import guidance from ambient Codex configuration. [Composition](02-agent-composition-and-snapshots.md#resolution) owns injection and capture.

[File Memory](08-file-memory.md) owns the root `memory` mapping, default-on switches, Model selection, and the runtime `memory/` directory beside this root. Memory files and maintenance bookkeeping are not resource sources or accepted-generation inputs.

[MCP Apps Host](09-mcp-apps.md#opt-in-and-compatibility) owns the default-disabled `webui.mcp_apps` mapping and the separate-origin sandbox configuration. WebUI adds this selection to native root and child Agents without rewriting Agent resources or sticky Thread selections or overriding tool permissions. Outbound ACP roots use their generic MCP selection.

[Bot and Connector Ingress](12-bot-and-connector-ingress.md#configuration-and-scheduling) owns `webui.bot` Agent and Model selections, optional instructions, and scheduling settings. Its `bot/` workspace is runtime content beside the selected root YAML, not a resource source. Private Connector settings and credentials use the instance database under that contract, not this file-resource catalog.

[Workbench keyboard shortcuts](webui/04-workbench-interaction.md#workbench-keyboard-shortcuts) owns the instance `webui.shortcuts` mapping and its defaults. The [composer send shortcut](webui/04-workbench-interaction.md#conversation-and-shared-composer) uses the separate `webui.send_shortcut` key.

`webui.new_run_summary_reminder` is an instance mapping with `enabled` (default `false`) and `threshold` (a fraction in `(0, 1]`, default `0.50`). Run compositions capture the mapping for [new-task summary reminders](05-runtime-subagents-and-surfaces.md#new-task-summary-reminders). YAML configuration and saved Run compositions accept legacy booleans as `enabled` with the default threshold. Omitted settings use both defaults.

[Live Mode](10-live-mode.md#configuration-and-executor) owns the optional root `live` mapping and existing Codex Model selection. Loading configuration never enables Live or starts microphone capture.

The root file owns restart-bound process settings, user-input delivery, global defaults, application tool switches, and WebUI collaboration preferences:

```yaml
schema_version: "1"

process:
  pricing_auto_update: true
  update_check: true
  terminal_update_check: true
  log_level: INFO
  log_format: pretty
  max_object_bytes: 268435456  # Restart-bound; see Local Storage and Recovery.
  subagent_detail_retention_days: 7  # Restart-bound; positive days or "never".

input:
  long_text_threshold_chars: 8000

tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  interaction_timeout_seconds: 120
  enable_codeact: true

agent_creation:
  allowed_agents: null
  default_agent: null
  allowed_models: []
  default_model: null

subagents:
  include: [code-reviewer, executor, explorer]
  max_concurrent: 8
  dynamic:
    enabled: false

webui:
  allowed_origins: []

defaults:
  project: project-agent-foundation
  agent: agent-assistant
  environment_profile: environment-native
  harness_plugins: []
  environment_run_extensions: []
  mcp_servers: []
```

`webui.allowed_origins` is a list of exact HTTP(S) origins or the literal `"*"`, defaulting to `[]`. Exact values normalize hostname spelling, default ports and an optional trailing `/`; credentials, non-root paths, queries, fragments and partial wildcards are invalid. Non-default ports remain significant. It is a restart-bound listener setting, not a Run input or a CORS allowlist. The [HTTP access boundary](05-runtime-subagents-and-surfaces.md#http-startup-and-access) owns additive admission, wildcard behavior and lifetime capture.

Initial setup adds the selected chat Model to `agent_creation.allowed_models` and leaves `default_model` unset.

Root `agent_creation` governs both Agents and Models for agent-initiated creation (`create_thread`, `create_worker`, and subagents); manual chat and worker creation remains unaffected. `agent_creation.allowed_agents` is `null` (omitted) by default to allow all configured native (`agent-*`) and ACP (`acp-*`) Agents, an explicit empty list `[]` to disable agent-initiated chat/worker creation (`can_create_threads = false`), or an ordered unique list of configured Agent IDs. `agent_creation.default_agent` is `null` by default (preserving self-inheritance on `project_id="current"` and Project/global defaults on cross-Project creation) or a configured Agent ID used whenever `create_thread` or `create_worker` omits `agent_id` (resolving via normal Project/Agent defaults instead of self-inheritance); when `allowed_agents` is non-null, `default_agent` must occur in `allowed_agents`. `agent_creation.allowed_models` is an ordered unique list of configured Model IDs, default `[]`; unknown references reject the generation. `agent_creation.default_model` defaults to `null`; a configured default must occur in `allowed_models`. Model-created chats and workers enforce `allowed_agents` and `default_agent` and use `agent_creation.allowed_models` / `default_model` only when explicitly overriding a native Model or when a native Agent omits its Model. Manual chat creation uses the composer selection.

`run_configuration` is the root [Harness Run configuration](../a13n-harness/06-execution-context-and-lifecycle.md#run-configuration), defaulting to unrestricted hostnames and `private_network_access: allow_local`, including when a partial object omits the field. Explicit `deny` is retained in canonical YAML. An Agent resource may specify a nullable `private_network_access` override. [Run composition](02-agent-composition-and-snapshots.md#resolution) resolves and captures the effective value. Configuration edits affect later root Runs only. Host Web requests and redirects, API-key Model clients, auxiliary Models and contextual MCP consume it. Restrictive configurations reject subscription Model transports whose SDK-owned requests cannot be checked. Host operations outside a Run use their own policy, not an active Run's snapshot.

`security.shell_review` is an optional application-owned shortcut with `enable` (boolean, default `false`), `guardian_credits` (boolean, default `false`; opt-in provider credit request linking when shell review is effective), `risk_threshold` (`low`, `medium`, `high`, `extra_high`, or null/omitted), `model` (Model resource ID or null/omitted), `on_flagged` (`deny`, `approval_required`, or null/omitted), and `on_error` (`deny`, `approval_required`, `allow`, or null/omitted). Disabled or omitted means no injection, not a prohibition: explicit Agent permission/review policy remains effective. Enabled merges the shortcut into one `ToolPermissionsCapability` before Run capture, with explicitly supplied shortcut fields taking precedence. Omitted/null fields inherit the Agent review configuration; without one, the threshold is `extra_high`, the Model is the effective Agent Model, `on_flagged` is `approval_required`, and `on_error` is `allow`. Setup materializes its reviewed selections in this root mapping. [Shell review composition](02-agent-composition-and-snapshots.md#shell-review-auxiliary-model) owns exact-rule merging, failure behavior, and frozen auxiliary Models.

`subagents.include` is an ordered unique list of release-owned names: `code-reviewer`, `executor`, and `explorer`. Omitted or `[]` includes none. Normal setup includes all three; `setup --advanced` offers all or none; individual names remain editor-configurable. These selections extend the root Run roster, not every descendant roster. They are composition inputs, not sticky Thread selections. The package owns the definitions; no definition files are copied into the configuration tree. `a13n-harness-ui config subagents` lists available roles and current inclusion. [Composition](02-agent-composition-and-snapshots.md#built-in-subagents) owns expansion, identity, inheritance, and conflict handling.

`subagents.max_concurrent` is a positive integer, default `8`, limiting locally running children in one root conversation across configured, built-in and dynamic children, including resumed segments. Admission through delegate, spawn and resume shares one serialized limit.

The subagent Model policy combines `agent_creation.allowed_models` with the immediate parent's effective Model ID in the captured Run. The union preserves configured order and appends the parent Model ID if needed. Declared children resolve their configured or inherited Model, including inherited composer overrides. The callable roster and `delegate` admission both apply the policy to the resolved child Model; an empty roster hides `delegate`.

`subagents.dynamic.enabled` defaults to `false`; only enabled root Runs expose `spawn_subagent`. The tool description lists the effective Model choices and the default: `agent_creation.default_model` if configured, otherwise the parent's effective Model. Thinking choices use the selected Model's existing validated thinking controls.

Legacy `subagents.dynamic.allowed_models` and `subagents.dynamic.default_model` keys lift into `agent_creation` at load time with a deprecation warning; conflicting values between legacy and canonical keys are rejected. Editing creation Models in WebUI migrates those keys into `agent_creation`, and historical stored snapshots lift them on read.

Terminal subagent results are delivered automatically. The Run capture freezes subagent settings; later configuration edits affect later Runs. Results and explicit messages can start eligible parent Runs and incur Model use. [Runtime](05-runtime-subagents-and-surfaces.md#observation-and-checkpointing) owns delivery and wake eligibility.

`tools.enable_ask_user_question` defaults to `true`. Newly resolved interactive native and ACP root Runs capture `tools.ask_user_question_mode`: `async` (default) exposes `ask_user_question_async`; `sync` exposes the blocking `ask_user_question`. Disabling the switch excludes both tools, including explicitly authored selections. [Runtime](05-runtime-subagents-and-surfaces.md#external-tool-executions-and-questions) owns eligibility and deferred compatibility.

`tools.enable_codeact` defaults to `true`; when enabled it includes the native Harness CodeAct Capability with `run_code`, `run_program`, and its explicit `store`, `load`, and `forget` state tools. State bounds and persistence semantics follow the [Harness CodeAct contract](../a13n-harness/18-codeact.md). An explicit Agent `codeact` Capability configuration can narrow or tune its native runners, but cannot bypass the global disabled switch. Ordinary tool visibility filters still apply. These switches participate in accepted generations and captured compositions; they do not alter active or previously captured Runs. [Composition](02-agent-composition-and-snapshots.md#resolution) owns reconstruction.

`input.long_text_threshold_chars` is a positive integer, default `8000`, or `null` to disable automatic text files. It counts Unicode characters in each submitted user-text block, not tokens or UTF-8 bytes. A block is eligible only when strictly longer than the threshold. A root Run captures the policy from its accepted generation and uses it for initial input and human steering; later configuration changes affect later Runs. The [root input contract](05-runtime-subagents-and-surfaces.md#long-text-input-files) owns conversion, readability checks, and failure behavior.

`tools.interaction_timeout_seconds` is a positive finite number, default `120`. It controls the terminal Host’s wait for each blocking question, approval or deferred result and the WebUI App’s deadline for each complete root decision batch. Open external Tool Executions have no interaction deadline. The old `ask_user_question_timeout_seconds` key is accepted as an input alias; output uses `interaction_timeout_seconds`. The [interactive contract](07-interactive-cli.md#waiting-and-cancellation) owns terminal expiry; the [App contract](05-runtime-subagents-and-surfaces.md#webui-interaction-deadlines) owns WebUI deadlines and continuation behavior.

The optional root `envd` object configures the App-owned local runtime. `envd.executable` is `null` for managed acquisition or an explicit absolute path, after user expansion, to `a13n-envd` or `a13n-envd.exe`. `envd.computer_use` defaults to `false` and permits desktop-capable local launches; an Agent still needs an execution profile and mount permissions granting Computer Use. Omission retains the embedding Host's executable selection, with desktop capability disabled. An explicit object overrides that executable selection. These fields are captured at App startup; saving them uses ordinary source validation/publication and reports restart required without launching, downloading or requesting OS permissions. Lifecycle and readiness belong to [local runtime setup](06-setup-and-environment-readiness.md#deferred-local-runtime-setup), independently of `defaults.environment_profile`.

The root `browser` object configures the optional shared Host browser. `mode` is `auto` by default or `disabled`. With computer sharing on, Auto prepares the selected backend at WebUI startup and admits tools for eligible Runs. These instance-wide settings are captured at App startup; publication requires an App restart to take effect.

| `browser.backend.kind`                      | Fields                                                                                                                                                                                                                                                          |
| ------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `local` (default when `backend` is omitted) | Root `executable` and `vnc_executable` are optional absolute Host paths after expansion. Null or omission enables discovery. `default_display_size` optionally sets the initial Linux virtual desktop size.                                                     |
| `external_cdp`                              | `endpoint` is a browser-level HTTP(S) or WS(S) URL or a source object (`{env: ...}` or `{credential_ref: ...}`). Optional `headers` maps HTTP header names to source objects. Header names are case-insensitively unique; transport-owned headers are rejected. |
| `a13n_runtime`                              | `base_url` is HTTP(S), optionally with a path prefix, without userinfo, query or fragment. `authentication` is `{kind: api_key, env: ...}` or `{kind: api_key, credential_ref: ...}`.                                                                           |

Plain CDP URLs exclude userinfo and queries; use a credential source for a secret-bearing URL. External backends reject non-null local-only fields. Invalid explicit backends and executable paths fail rather than selecting a fallback. The local browser profile uses `<data_root>/browsers/profile` across all Threads and Projects. [Host Browser](11-browser.md#host-preparation) owns runtime preparation and explicit checks.

`process.pricing_auto_update` defaults to `true` and controls the App-owned upstream price updater. It is restart-bound, not a Model or Agent resource setting. The [App lifetime](05-runtime-subagents-and-surfaces.md#app-lifetime) owns update and shutdown behavior.

`process.update_check` defaults to `true` and enables the [WebUI update and advisory checks](webui/04-workbench-interaction.md#update-notices) and the [terminal startup release check](07-interactive-cli.md#startup-and-terminal-ownership). `process.terminal_update_check` also defaults to `true` and remains an additional terminal-only switch. These process settings take effect at launch. The root `--no-update-check` flag skips detection for one invocation of either surface; the source-development `make a13n-harness-ui` target always sets it. `a13n-harness-ui update` explicitly requests installation independently of detection settings.

`process.log_format` controls noninteractive logging; interactive diagnostics use structured files.

The root also accepts `display.theme` (`auto` by default, or `dark`/`light`), `display.mode` (`concise` by default), `display.show_status` (true), `display.max_tool_result_lines` (5, range 1–200), and `display.max_tool_argument_chars` (8192, range 128–65536). The CLI reads these at startup; explicit launch or live mode selections take precedence. These are presentation settings, not model or permission controls. Listener bind address and API key are process-local `a13n-harness-ui webui` arguments, not desired-resource configuration. The [interactive contract](07-interactive-cli.md) owns terminal behavior.

The data root is a bootstrap locator resolved before parsing this tree: explicit `--data-root`, then `A13N_HARNESS_UI_DATA_ROOT`, then `<config-directory>/data`. It owns both local persistence and the installed Content Plugin catalog. It is deliberately absent from `a13n-harness-ui.yaml`, so an invalid root edit cannot hide the SQLite database that retains the prior accepted generation. Selecting another data root opens a distinct local workstation dataset and never implies migration.

`config path` resolves both locations without parsing files. `config validate` loads the selected tree and checks its composition against the installed catalogs. Before the default YAML exists, validation and first startup use the same onboarding generation with installed Content Plugins. It reports the candidate's diagnostics and `candidate_generation_digest` when loaded. The compatibility field `accepted_generation_digest` is null: neither command opens the App, initializes storage, imports accounts, or selects a generation. `config show` and `config subagents` open the App and query the accepted generation.

Relative process paths resolve from the root file's directory. Resource paths that represent Project roots must be explicit absolute paths after user expansion; their stored meaning never depends on the App's current working directory.

## Outbound HTTP Proxies

Standard `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` and `NO_PROXY` variables and lowercase forms are process inputs, not YAML resource fields or captured credentials. Host-owned Web requests, remote HTTPS MCP connections and update checks use the HTTP library's native proxy routing. [Model transport](../a13n-harness/16-input-model-and-output.md#model-construction-and-resolution) owns Model routing.

Operator-configured proxies are trusted outbound infrastructure and own destination DNS resolution and network restrictions. Direct and `NO_PROXY` routes for Host Web use the [shared outbound endpoint policy](../a13n-harness/22-provider-subsystem.md#outbound-endpoint-policy). The captured `run_configuration.allowed_hosts` checks declared URL hostnames on both direct and proxy routes. TLS verification is enabled by default under the shared [operator-controlled outbound TLS contract](../a13n-harness/15-security-compatibility-and-tradeoffs.md#operator-controlled-outbound-tls). Redirect checks, deadlines and response bounds remain in force; proxy failure never falls back to direct. Plaintext loopback MCP and plaintext local/provider-private Envd attachments stay direct rather than moving their local-link traffic to a proxy.

## Common Resource Envelope

YAML resources use a small common envelope followed by a kind-owned body:

```python
class ResourceDocument(BaseModel):
    schema_version: Literal["1"]
    kind: ResourceKind
    id: ResourceId
    name: str
```

`ResourceId` is a stable concise kind-prefixed identity such as `agent-reviewer`, `mcp-github`, or `project-foundation`. A filename is presentation only and need not equal the ID. IDs are unique within one resource kind. Renaming a file or an explicit resource's display name does not change identity. MCP wrapper keys derive their resource IDs, so changing a key can change identity under the MCP normalization rules. Changing `id` creates a different logical resource and can leave existing Thread selections unresolved.

Model, native Agent, and ACP Agent resources accept an optional `description` for task suitability, up to 2048 characters. It defaults to an empty string and is independent of instructions and ACP peer configuration.

Unknown additive fields in supported configuration schemas are preserved with warnings and are not applied. Obsolete fields follow the same rule. Invalid known fields, duplicate IDs, duplicate YAML keys, aliases, anchors, merge keys, custom tags, non-finite values, excessive nesting, oversized sources, invalid UTF-8, and unsupported schema versions fail the candidate generation.

The owning contracts define the bodies:

| Kind                                               | Owner                                                                                                                                                |
| -------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| Model                                              | [Agent and MCP Composition](02-agent-composition-and-snapshots.md#models) and [Model Authentication](02a-model-authentication-and-account-stores.md) |
| Harness Plugin, Environment profile, Run Extension | [Extension Discovery and Management](01a-extension-discovery-and-management.md)                                                                      |
| MCP server                                         | [Agent and MCP Composition](02-agent-composition-and-snapshots.md#mcp-servers)                                                                       |
| Agent                                              | [Agent and MCP Composition](02-agent-composition-and-snapshots.md#agent-resources)                                                                   |
| Markdown subagent                                  | [Agent and MCP Composition](02-agent-composition-and-snapshots.md#canonical-markdown-subagents)                                                      |
| Project                                            | [Projects, Threads, and Environments](04-projects-threads-and-environments.md#projects)                                                              |

## External ACP Agents

An `acp_agent` resource in `acp_agents/` uses the `acp-` ID prefix. A resource selects an executable and argument vector directly or starts from a data-only preset: `antigravity`, `claude_code`, `codex`, `gemini_cli`, `github_copilot`, `opencode`, `goose`, `kimi_cli`, or `custom`. An explicit command and arguments override the preset fields. Provider credentials stay in the external Agent's account store. ACP is an Agent source and has no Harness Model selection.

`default_options` maps up to 64 peer option IDs to non-empty strings or booleans. IDs contain 1–128 characters without surrounding whitespace or control characters. Configuration validation checks the YAML structure without launching the Agent. [Outbound ACP options](14-agent-client-protocol.md#discovery-authentication-and-options) defines live discovery, precedence, and fallback. [Resource discovery](05-runtime-subagents-and-surfaces.md#host-only-thread-collaboration-capability) defines the bounded profile metadata derived from these defaults.

An explicit connection check launches the saved executable and reads its ACP initialization response. The check reports executable availability and advertised authentication operations; login state is unknown at this point. A protocol login calls `authenticate` using an advertised Agent method and can ask the operator to continue in the provider's browser. Login completes when the Agent returns success. Logout is available when the Agent advertises it and completes on its successful response. Authentication elicitations belong to the configuration owner, outside Thread history and Run admission. When an Agent returns a terminal method, the connection check presents the configured invocation plus the method's arguments and environment variable names. The operator uses their own terminal for this flow; only an Agent method can be sent to `authenticate`.

## Accepted Generation

```mermaid
sequenceDiagram
    participant Sources as Configuration tree
    participant Loader
    participant Catalogs
    participant Objects as Immutable objects
    participant DB as SQLite

    Loader->>Sources: scan and stable-read bounded files
    Loader->>Loader: validate known fields, retain additive fields, and resolve IDs
    Loader->>Catalogs: validate selected Capability and extension keys
    Loader->>Loader: validate Agent graphs, defaults, and Projects
    Loader->>Objects: publish normalized resource generation
    Loader->>DB: compare-and-select accepted generation digest
```

The loader captures configuration directory membership and each file's identity, size, modification time, bytes, and digest. It also captures release-owned built-in Markdown sources and their exact digests, plus current Content Plugin metadata, editable directory paths, diagnostics, and usable canonical Markdown. It retries a bounded number of times when membership or a file changes during capture. The source-generation digest covers the provenance fingerprint and the complete normalized configuration, including schema-supplied defaults and preserved additive fields, not timestamps. The provenance fingerprint includes the normalization-format revision, ordered source-relative identities, exact source digests, plugin diagnostics, and normalized Project root paths. Source-time path normalization can observe a changed symlink target without changed YAML bytes; the normalized roots therefore also participate in generation identity. A changed normalized result automatically produces a new generation digest, so adding, changing, or removing defaults during an upgrade does not require user edits or a manual normalization-revision bump. Per-file byte digests and existing historical generations remain unchanged; historical captures retain their original content and references. Acceptance publishes the newly loaded normalized configuration and selects its object reference without comparing it with an older accepted snapshot. Reacceptance refreshes the accepted reference and resource indexes; old immutable objects are not rewritten. Normalized resource content has its own canonical digests, so presentation-only edits create a new source generation without changing behavior-derived identities such as an Environment profile digest.

Acceptance is all-or-nothing. Publishing immutable content can leave harmless unreferenced objects, but SQLite selects a generation only after every selected resource, catalog key, graph, credential reference, and default validates. A failed candidate never removes or partially updates the previous accepted generation.

The accepted generation contains normalized definitions and exact source digests. Native settings and extension configuration dictionaries remain opaque JSON-compatible values: keys, nulls, nesting, and string whitespace are preserved. Harness UI does not reject arbitrary payload keys because their names resemble credentials. Installed Harness/Pydantic AI and extension implementations own their argument semantics; UI-owned resource envelopes, references, authentication, and wiring retain their own validation. It contains no Host-resolved credential value, native Capability, Plugin, MCP client, Provider, Environment adapter, active Thread, or Environment state. Opaque payload values are persisted unchanged and are not a secret-scrubbing boundary.

## File Mutation and Last-Write-Wins

Manual editing is always supported. A valid external save enters the next accepted generation; an invalid or incomplete save produces diagnostics while the previous generation remains active.

App configuration-file mutations default to last-write-wins publication. A replacement can guard the selected source with its last read digest. The CLI can locate, validate, and show configuration and can invoke separately defined explicit imports, but it exposes no generic create, update, or delete operation for desired resources.

The App mutation request is:

```python
class ResourceMutationRequest(BaseModel):
    content: str
    expected_source_digest: str | None = None
```

Rules:

1. Creation and update submit replacement content for an approved source path. An existing destination is replaced. When `expected_source_digest` is supplied, it is the lowercase SHA-256 of the existing source bytes. A changed or missing source returns `configuration_source_conflict` (HTTP 409). The App checks the digest before candidate validation and again immediately before replacement.
2. Deletion removes the current non-root source without a digest precondition. An already absent source is a successful no-op.
3. New content or removal is validated as part of a complete candidate generation before publication. The replaced or removed source need not itself parse successfully; other current sources must form a valid candidate with the requested change. Source paths, regular-file bounds, encoding, schema, and composition validation remain in force. Validation alone returns a candidate digest without publishing or accepting it; publication repeats validation rather than treating that digest as a write precondition.
4. Publication uses a same-directory temporary file, file sync, and atomic replacement, followed by directory sync. The App serializes its mutations; direct editors can still write between the final digest check and replacement.
5. An unguarded save uses the last filesystem write to the selected path. Writes to unselected paths are not undone. Validation is not a transaction over concurrent edits; automatic reload accepts the latest valid generation and retains the prior accepted generation when current files are invalid.
6. Direct editor writes do not need a Harness UI token or command. They participate through the same stable-read and generation-validation path.

A completed source write is not a promise that its bytes remain current after another writer saves. Source digests identify accepted source content; the generation digest remains a provenance field, not a write precondition. Internal SQLite head selection and immutable-object integrity follow [Local Storage](03-local-storage-and-recovery.md); last-write-wins file publication does not change Thread, continuation, or execution concurrency contracts.

### Global instructions and MCP connections

Owners create or edit `AGENTS.md` through `PUT /api/configuration/sources/AGENTS.md`. This path accepts bounded NUL-free UTF-8 text. Omitting `expected_source_digest` creates a missing file only; replacing an existing file requires its digest. The source API rejects deletion of global instructions. Saving empty content clears the guidance for later Runs.

`GET /api/mcp/{server_id}/connection` returns the accepted server name, source digest, editability, transport, roots policy, startup error policy, authority, tool prefix and object-reference rules. A `stdio` transport carries the command, arguments and environment; `http` carries the URL, handshake timeout, OAuth configuration and headers. Environment and header entries expose only `{kind: env, env: NAME}` or `{kind: saved}`. Raw MCP source content remains unavailable.

Owners send the connection fields and `expected_source_digest` to `PUT` on the same route. Each entry names an environment variable (`env`), supplies a write-only string (`value`), or retains a literal at the same server, transport and key (`keep_saved`). Omitted keys are removed. An unknown saved key fails validation. The complete source digest guards sibling edits as well as changes to this server. The App preserves tool selection, unrelated fields and sibling servers, validates the complete candidate and publishes through the source mutation contract. A wrapper entry's name determines its ID and stays fixed. Wrapper entries accept `object_ref_tools` alongside `tools`.

### Agent Tool-Proxy Configuration and Preview

Agent YAML owns tool-search groups. `config show` exposes a static preview for Agents with grouping configured: the Agent ID, authored grouping configuration, and configured MCP/Harness Plugin source identities with enabled membership and `active`, `dormant`, `direct`, or `disabled` presentation. It uses Agent creation defaults, not a particular Thread's sticky selections or live tools. Neither preview nor validation constructs MCP clients or discovers tools.

Grouping semantics and immutable Run capture belong to [Agent composition](02-agent-composition-and-snapshots.md#tool-search-groups). WebUI edits the Agent search switch, search configuration and named groups with MCP, Harness Plugin and Capability membership. Explicit MCP tool discovery and secret-preserving selection updates follow the browser configuration contract.

## First-use Initialization

[Setup and Environment Readiness](06-setup-and-environment-readiness.md) owns the explicit guided initialization shared by surfaces. It uses this same source tree, complete candidate validation, and last-write-wins publication. It creates no alternate settings store and never rewrites an existing installation merely because a new template is available.

## Background Compaction

Root `background_compaction` contains `enabled` (default `true`) and `blocking_threshold` (default `0.95`, greater than zero and at most one). Starter configuration writes both values explicitly. Run composition captures the policy. It switches an enabled native compaction Capability to App-owned background generation for root Threads. Harness UI selects this mode at root Run reconstruction; both inline and asynchronous subagents retain synchronous compaction. Harness leaves this execution policy to the Host. Existing captures without the field retain synchronous behavior. Memory organization retains its synchronous composition.

Setting `background_compaction.enabled` to `false` disables new background generation for later captured Runs while preserving delivery of already retained results. The blocking threshold uses Harness's [background policy](../a13n-harness/09-context-and-memory.md#background-execution-and-result-application); the common compaction trigger and Model context characteristics remain independent. Harness itself retains its synchronous default. [Local Storage and Recovery](03-local-storage-and-recovery.md#retained-background-compaction) owns result persistence, checkpoint acknowledgement, interruption, and shutdown.

Harness UI inherits the default [Harness context recovery policy](../a13n-harness/09-context-and-memory.md#context-recovery) for roots and children. Recovery is trusted runtime behavior independent of authored compaction configuration and background mode.

## Goal Iteration Policy

Root YAML `max_goal_iterations` is an integer with default `10`. It limits additional self-check continuations after the initial response for [Goal submissions](05-runtime-subagents-and-surfaces.md#goal-execution). Values at or below zero disable automatic Goal follow-ups, not ordinary execution. Admission captures the effective value in Goal state; later configuration edits do not change an active, deferred, or gracefully restarted Goal's budget. This setting does not alter native request/tool/usage limits and is not a sticky Thread selection.

## Global Defaults

The App first resolves the new Thread's optional Project from explicit creation input or the global Project default; explicit null suppresses that default. The selected Project contributes its [creation configuration](04-projects-threads-and-environments.md#project-creation-configuration) automatically for omitted creation axes. It does not become a live inheritance layer for existing Threads. The App resolves each supported creation axis in this order:

```text
explicit Thread creation selection
then selected Project creation default
then selected Agent default, where that Agent owns the axis
then root YAML global default
then the release-owned Full Control Environment profile (`environment-native`)
```

The resulting Thread stores exact resource IDs, with null for an unselected optional Project. `defaults.project` is optional and is not generated by normal setup. Without an explicit creation Project or global Project default, a new Thread runs using its own scratch directory under the [projectless Thread contract](04-projects-threads-and-environments.md#threads-without-a-project). Later global-default or file changes alone do not rewrite an existing Thread's selections. A Thread Run with no configuration patch therefore uses that Thread's previous sticky values. [Interactive CLI resume](07-interactive-cli.md#project-selection-and-resume) explicitly refreshes the saved MCP selection through a configuration mutation using current defaults.

Creation inspection reports the winning source per axis from this same resolver, including explicit null Project and empty collection selections. Sources distinguish explicit input, Coordinator, Project, Agent, global defaults, and built-in fallback. Existing sticky Thread selections are labeled as Thread values; matching a current default does not prove the historical origin of a stored ID. No historical inheritance provenance is inferred or persisted by this inspection.

The Agent selection is resolved before axes that can use that Agent's defaults. A Project cannot recursively select another Project, and Agent-owned Model/Capability behavior remains in the selected Agent resource. A projectless Thread skips the Project layer.

Collection defaults are ordered exact resource IDs. The first explicitly supplied collection wins as a whole; collections are not concatenated or unioned across layers. Omission continues fallback and an explicitly empty collection selects none. A missing referenced resource, wrong-kind reference, or duplicate default rejects the candidate generation.

## Automatic prompt caching

The root `auto_prompt_cache` policy has three fields. `default` accepts a Boolean or `5m`, `30m`, `1h`, or `12h` and defaults to `true`. The optional `anthropic` slot accepts a Boolean, `5m`, or `1h`; the optional `openai` slot accepts a Boolean, `30m`, or `12h`. An omitted or null slot inherits `default`. A scalar sets `default` alone; `all` and `off` are aliases for `true` and `false`, including inside the mapping. Values are strict and unknown fields are invalid. Canonical serialization omits the default policy and writes only the active fields for other policies. [Model composition](02-agent-composition-and-snapshots.md#models) resolves the policy; model files retain their authored settings.

## Chat titles

The optional root field `chat_title_model` references a configured Model for automatic and manual WebUI chat titles. When omitted, title generation uses the current chat Model. The utility Model uses the selected chat's Run configuration. Title URL hints always use `private_network_access: deny` and retain the hostname policy.

`auto_chat_title` defaults to `true`. Automatic naming uses an extra model request on the first human submission of an eligible new chat. Setting it to `false` leaves manual title generation available.

`chat_title_instructions` is an optional root string of up to 16,384 characters. Empty and whitespace-only values use the defaults and are omitted from canonical serialization. Nonblank instructions override the default style, language, and formatting for both title paths. The model still returns only a title and treats conversation inputs as reference data.

Both title paths include at most 4,000 characters of the selected configuration's global `AGENTS.md` as escaped, reference-only user-prompt content. Blank or missing guidance is omitted. The default instructions use this excerpt for terminology and conventions, including the communication language when the user's messages have no clear language. Project guidance is excluded.

## Chat retention

`thread_retention` sets the instance's [Thread lifecycle retention policy](03-local-storage-and-recovery.md#thread-lifecycle-retention). `archive_after_days` defaults to `30`; `delete_after_archive_days` defaults to `7`. Each field accepts a positive integer number of days or the literal `never` to disable that phase independently. Missing fields inherit these defaults; normalization preserves explicit `never` values.

Storage maintenance captures the current accepted generation. It skips lifecycle changes without an accepted generation and rechecks that generation in the transaction for each archive or deletion. A new accepted policy applies to subsequent sweeps without rewriting timestamps or requiring an App restart.

## Input predictions

| Field                              | Default | Purpose                                                                                                       |
| ---------------------------------- | ------- | ------------------------------------------------------------------------------------------------------------- |
| `input_prediction.enabled`         | `false` | Enable composer suggestions for eligible WebUI chats. Native chats replay their settled Model request prefix. |
| `input_prediction.model`           | Unset   | Reference to a configured Model for standalone suggestions in ACP chats. Unset disables ACP suggestions.      |
| `input_prediction.include_workers` | `false` | Include eligible Coordinator workers when suggestions are enabled.                                            |

The Host owns the prediction prompt. The [Workbench interaction contract](webui/04-workbench-interaction.md#composer-input-predictions) defines request eligibility and result delivery.

## Inbox

`inbox.enabled` defaults to `true`. Each Run captures the value when it resolves its composition. A Run that captured `false` exposes no `post_to_inbox` tool, no Inbox instructions, and no Inbox reminders to any agent, including Coordinators and Bot. The setting does not delete or hide existing Inbox items, and the Inbox API and WebUI view remain available. [Inbox Posting](05-runtime-subagents-and-surfaces.md#inbox-posting) defines the agent-facing behavior when the setting is on.

`inbox.auto_mark_read` defaults to `true`. The current accepted value controls automatic reading in owner chats and is exposed as `app.inbox_auto_mark_read` on the owner status API. Changes apply without restarting. This setting is independent of agent posting (`inbox.enabled`) and leaves explicit item actions available. See [Inbox in chats](webui/04-workbench-interaction.md#inbox-in-chats).

## Dictation

Root `dictation` configures private WebUI draft transcription independently of the conversation Model. `backend` is `model` by default: a non-null `model` selects an audio-input Model resource; null disables dictation. Existing `dictation.model` configurations retain this behavior. Native subscription login alone never selects or enables the Codex backend.

`backend: codex` uses `codex.account` (a native Codex account ID) or `codex.group` (a Codex subscription group resource ID), never both. With neither field, it uses `codex-default` under the existing one-time default-group publication policy. An explicitly deleted default group is not recreated. Explicit group references must resolve to Codex groups; native account availability is checked at use. A missing or unusable selected source fails rather than switching backends. Codex dictation needs no Model resource or API key. ASR is selected by the Codex transcription service. `codex.model` names the correction LLM directly, defaults to `gpt-6-luna`, and is editable from the release-owned supported Codex model catalog. General settings shows the backend and subscription source; preset and context controls remain in a collapsed advanced disclosure.

ASR and correction independently select eligible accounts from the same configured group using its selection and cached allowance policy for the correction model. An explicit account forms a single-member group. Native refresh and persistence remain provider-owned. The upload is file-only WAV with no HTTP transport retry or redirect following. After a definite HTTP 401 or 429 rejection, ASR records the account rejection and tries another eligible member, at most once per account after native authentication handling. Timeouts, network failures, transport challenges, and other responses do not replay the upload. An unavailable or exhausted source returns a structured `subscription_group_unavailable` error.

Correction is a text-only, no-tools, low-reasoning utility call using normal subscription-group account failover, without conversation model history. Empty transcripts skip correction; correction failure returns the raw transcript with `warning: cleanup_failed`. A correction request never repeats ASR.

Instance-key clients use these private, stateless utility endpoints. The incremental endpoints require the Codex backend (`dictation_unconfigured` otherwise) and cancel active work on client disconnect. None append messages or trigger a Run.

| Endpoint                       | Input and result                                                                                                                                                                                          |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `POST /api/dictation`          | One base64 WAV with optional reference fields. Audio-input Models handle the whole request; Codex recordings that have not sent a chunk run ASR and correction in one request. Returns `{text, warning}`. |
| `POST /api/dictation/chunk`    | One base64 WAV (at most 1,000,000 base64 characters). Runs Codex ASR without reference lookup or correction. Returns `{text}`, with empty text for no recognized speech.                                  |
| `POST /api/dictation/finalize` | One assembled `transcript` (at most 500,000 characters) and the same bounded reference fields as `/api/dictation`. Runs correction once for nonempty text and returns `{text, warning}`.                  |

`context_words` defaults to 2,000, bounded to 0–10,000 on each side. The browser freezes draft text before, inside, and after the selection, the title, and nearby authored conversation prose before recording. Draft surroundings consume the word budget first. Each draft field is capped at 100,000 characters; nearby prose is capped at 500,000 characters. Reference text helps correct plausible recognition errors; output contains only the dictated fragment, preserves spoken language and meaning, and treats neither speech nor reference text as executable instructions. [Workbench interaction](webui/04-workbench-interaction.md#conversation-and-shared-composer) owns insertion and recovery.

For spelling and terminology, dictation also uses the names of explicitly attached draft items, the selected Project name, the selected local workspace's basename and shallow directory names, and excerpts of the instance and selected workspace `AGENTS.md`. Existing Threads use their saved Project and working-directory selection; new drafts may identify a Project whose default workspace scope matches the draft. Linked worktrees, Device Environments, and Thread files are not scanned. `--no-share-computer` disables workspace filesystem reads; it does not remove already loaded instance guidance. Workspace lookup is best-effort and time-bounded. Platforms without no-follow directory-handle support supply names from saved configuration and instance guidance without scanning the local workspace. Only the selected workspace root is inspected; the service does not read Memory or follow symbolic links to guidance files.

The provider receives this context as reference data. Project and file names and guidance do not set workflow, persona, formatting, or output language. They can only clarify plausible speech recognition errors; the speaker's language and meaning control the result. `context_words: 0` disables workspace and global context, attachment-name hints, and surrounding draft and chat text; the title, explicitly selected text, and reply quote still apply.

## Media Understanding Defaults

Root `media_understanding` maps optional `image`, `video`, `audio`, and `document` fields to Model resource IDs. Omitted or null per-kind values retain Harness environment fallback; they do not disable it. Non-null references must resolve to Models declaring the corresponding native input capability. Missing references and incompatible capability edits reject the entire candidate, including deletion of a referenced Model. Validation does not initialize providers or credentials.

These are global composition inputs, not Thread, Project, or Agent overrides. WebUI **Settings → Models → Caching & media** exposes purpose selectors through the unified root source draft and publication boundary, while Model list rows retain read-only default indicators and a link to that tab. Selectors expose declared capabilities, configured IDs, and only the kinds with environment fallback configured, never ambient values or credentials. [Composition](02-agent-composition-and-snapshots.md#media-understanding-auxiliary-models) owns capture and execution precedence.

## Credentials

Model and Provider resources contain credential references, never credential bytes. MCP environment and header fields additionally accept literal strings in user-owned YAML/JSON sources:

```python
class EnvironmentVariableSource(BaseModel):
    env: str
```

Model API-key authentication, MCP headers, MCP command environments, and Provider adapter credentials can name environment variables. Subscription Model authentication names a provider-compatible account-store kind under the rules in [Model Authentication and Compatible Account Stores](02a-model-authentication-and-account-stores.md). A Run resolves current credential material immediately before or during native use. Resolved values never enter accepted generations, SQLite, immutable compositions, model context, diagnostics, or telemetry. User-authored MCP sources may contain literal values; the loader replaces these with exact source-field references and omits MCP source text from captured source documents and configuration display. References retain the relative file path, source byte digest, and field path, not the value. Runtime reads require the original file to remain available with the captured digest; missing or changed sources fail before dispatch rather than using redacted values or silently changing captured configuration. A new generation and Run can use edited literals. Environment-variable references retain their existing runtime-rotation behavior.

## Dynamic Values

| Change                                               | Effect                                                                                                 |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| Valid resource file edit                             | Later Runs resolve the new accepted content; an active Run is unchanged                                |
| Invalid or partial multi-file edit                   | Previous accepted generation remains active                                                            |
| Global default edit                                  | Affects newly created root Threads only                                                                |
| Thread configuration patch                           | Affects the admitted Run and subsequent Runs; omitted axes retain prior Thread values                  |
| Project root edit                                    | Affects later Runs of Threads selecting that Project                                                   |
| Secret value behind an unchanged reference           | Later native construction resolves the current value                                                   |
| Compatible Codex or Grok account-store change        | The next subscription-backed Model request resolves the current shared account                         |
| Newly installed extension or Capability contribution | Becomes available after catalog refresh and a successful generation; it is not auto-selected           |
| Content Plugin install or uninstall                  | Updates later generations; uninstall deletes live files even when an admitted Run captured their paths |
| Updated already imported Python extension code       | Requires a new App process                                                                             |

## Failure Semantics

| Failure                                             | Outcome                                                                            |
| --------------------------------------------------- | ---------------------------------------------------------------------------------- |
| Missing root file selected explicitly               | Startup or reload fails explicitly                                                 |
| Malformed, unstable, or duplicate resource source   | Candidate generation is rejected                                                   |
| Unknown resource reference                          | Candidate generation is rejected with the owning source location                   |
| Catalog key unavailable or ambiguous                | Candidate generation is rejected; no similarly named fallback is chosen            |
| Concurrent App or editor file write                 | The last write to each selected source path wins                                   |
| Credential lookup failure                           | Current Run fails before the dependent external dispatch                           |
| Atomic publication fails before source replacement  | Previous accepted source and generation remain authoritative                       |
| Generation selection fails after source publication | Previous accepted generation remains selected; reload retries the published source |

## Compatibility

The root `schema_version` governs tree layout and global fields. Canonical resources carry their own kind schema version. New MCP resources and wrappers use version 2 under the [MCP tool selection contract](02-agent-composition-and-snapshots.md#mcp-tool-selection); unversioned wrappers retain version-1 normalization for compatibility. A format migration writes ordinary inspectable files through the same validated last-write-wins boundary. Existing content is never reinterpreted under a new version.

Within a supported version, root configuration sections, resource envelopes, Project roots/defaults, Capability selections, tool-search groups, canonical subagent metadata, and retained generation/source envelopes accept additive JSON fields. Readers preserve those fields in normalized round trips without applying unknown behavior. Source loading logs unknown field locations and names, never their values, so a typo remains diagnosable without disabling the whole tree. Managed read-modify-write operations preserve unrelated known and unknown fields; explicit full-source replacement still replaces the submitted document.

Known types, required fields, references, graph rules, and supported version/kind discriminators remain strict. Authentication sources, MCP transports/value sources, and Agent-versus-Markdown selectors are closed execution contracts, not additive metadata. Native Harness settings and tool-search configuration follow their owning schemas. Explicitly forbidden semantics, including obsolete question-tool policy names, authored Markdown `model`, and recursive Project defaults, remain errors. Unknown fields cannot grant a new credential source, transport, or execution authority. Changes that require older readers to enforce new semantics require an explicit incompatible version or discriminator transition, not an ignorable field.

Writers omit semantically absent newly introduced optional fields where the historical shape allows it: empty Project `defaults` is omitted, while explicit empty selection lists remain present. This reduces avoidable incompatibility but cannot retrofit tolerant readers into already released strict packages; populated new features require a reader supporting those features. Historical format checks are separate from database structural compatibility and do not promise arbitrary old-wheel interoperability.

## Invariants

1. Files are the only editable desired-resource authority.
2. Each resource has one stable ID; an MCP source file can define multiple resources without duplicate physical source rows.
3. One accepted generation is complete and coherent across the whole tree.
4. Invalid intermediate edits never partially replace the accepted generation.
5. Managed configuration writes validate the complete candidate and publish under the owning last-write-wins source contract; the CLI exposes no generic desired-resource write.
6. Project and global defaults initialize new Threads under the documented precedence and never live-update existing Thread selections.
7. Host-managed authentication and MCP credentials remain references until fresh Run construction; user-owned MCP sources may hold literal credentials. Opaque native payloads are copied verbatim, so users must not rely on automatic credential detection or removal there.
8. Installed runtime-package or Content Plugin availability never grants selection.
