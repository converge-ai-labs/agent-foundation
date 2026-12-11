# Environment Skill Sources

## Design Position

Harness UI exposes Harness file Skills as an Agent-selected Capability without creating a second managed Skill resource. A selected `skills` Capability discovers ordinary `SKILL.md` directories through the current Run's entered Environment. Project-local, user-local, and installed [Content Plugin](01b-content-plugin-repositories.md) Skill files are directly editable through their owning Environment mounts. Release-owned Skills and their bundled documentation are read-only package resources. Skills do not become Harness UI desired resources or SQLite rows.

The [Harness Skills contract](../a13n-harness/09-context-and-memory.md#skills-and-discovery) owns Skill document parsing, catalog freezing, selection, model-facing routing, and read observation. Harness UI owns only the Host source set, Environment routing, user Skill root exposure, and immutable source configuration captured for a Run.

## Boundaries

| Concern                                                                  | Owner                       | Harness UI relationship                                                                               |
| ------------------------------------------------------------------------ | --------------------------- | ----------------------------------------------------------------------------------------------------- |
| Skill format, catalog limits, conflicts, and run-frozen model projection | Harness `SkillsCapability`  | Supplies an explicit ordered `SkillManager` for each reconstructed Agent node                         |
| Built-in Skill files and documentation                                   | Harness UI release          | Exposes package content through a read-only file mount                                                |
| Project Skill files                                                      | Project root owner          | Exposes each captured root through its existing Environment mount                                     |
| User Skill files                                                         | User at `~/.agents/skills`  | Exposes that directory through an exact Project mount or a dedicated read-write Environment mount     |
| Content Plugin Skill files                                               | Installed plugin catalog    | Uses the declared Skill subdirectory of a read-write plugin-directory mount                           |
| Additional Skill roots                                                   | Agent resource              | Stores Environment-logical paths in `skills` Capability configuration                                 |
| Environment path layout and authorization                                | Harness UI Host and Harness | Uses Host-path-preserving or virtual roots, then resolves each source through the entered mount table |
| Direct Skill authoring                                                   | User or Project owner       | Remains ordinary file editing                                                                         |
| Content Plugin acquisition                                               | Harness UI CLI              | Installs Git-derived editable local bundles through explicit commands                                 |

A Skill is not a Harness UI configured resource. Harness UI surfaces can report the selected Capability configuration and bounded Run diagnostics. The CLI installs or uninstalls whole Content Plugins rather than individual Skills; users edit installed files directly, and an Agent with Environment file tools can edit them through the plugin's file mount.

## Agent Configuration

The release-owned Capability catalog contains the `skills` key. An Agent selects it like any other Capability:

```yaml
capabilities:
  - capability: skills
    configuration:
      roots:
        - /work/agent-foundation/team-skills
        - /work/design-notes/product-skills
```

The conceptual Harness UI configuration is:

```python
class SkillsConfiguration(BaseModel):
    roots: tuple[EnvironmentLogicalPath, ...] = ()
```

`roots` contains ordered unique canonical absolute paths in the Harness aggregate Environment namespace. These are additional required sources and not replacements for automatic discovery. Full Control, Sandbox, and any other Host-path-preserving adapter use the canonical Host filesystem path of a mounted Project or user Skill root. A virtual-layout adapter uses a route such as `/workspace/team-skills` or `/environment/reference-project/product-skills`; that route is never a Provider-internal path. Roots cannot name `~`, a relative path, or a path outside the current Run's routes. Each path must resolve when the catalog is prepared, so switching between Host-preserving and virtual layouts can require a corresponding explicit-root configuration change.

Capability omission disables Skill discovery and omits the built-in and dedicated user Skill mounts for that Agent Run. An empty `roots` list keeps automatic sources enabled.

## Run Source Set

For a Run whose root Agent selects `skills`, Harness UI constructs sources from the captured initial mount set in this precedence order, from highest to lowest:

1. additional explicit roots, with a later configured root winning over an earlier root;
2. the first captured local root's `/.agents/skills` directory;
3. later captured local roots' `/.agents/skills` directories in selection order;
4. installed Content Plugin Skill roots, with lexicographically later plugin IDs winning over earlier IDs;
5. the dedicated user Skill mount backed by `~/.agents/skills`;
6. Coordinator-only release-owned Skills from the read-only `builtin-coordinator-skills` mount (included only when the Run's root Agent is a Coordinator Thread);
7. release-owned Skills from the read-only `builtin-skills` mount.

A Run without local roots omits both local-root source tiers, independently of Project grouping. Built-in, user, Content Plugin, and explicit Skill sources remain selected under the same rules; the configuration file mount does not automatically contribute Project Skills. Ordinary Threads, managed worker Threads, and delegated child Runs omit `builtin-coordinator-skills`.

Harness conflict policy is `prefer_later`; Harness UI supplies sources in the reverse order needed to realize that precedence. Plugin source IDs use `a13n-harness-ui:content-plugin:<plugin-id>` and do not depend on installation order or directory enumeration. Source IDs are deterministic from source kind and captured mount alias or explicit-list position. The same Skill `name` therefore resolves predictably while retained catalog items preserve their winning source ID and Environment path.

For Full Control, Sandbox, and other Host-path-preserving adapters, automatic local-root sources preserve the captured canonical Host paths:

```text
<first-local-root>/.agents/skills
<second-local-root>/.agents/skills
<third-local-root>/.agents/skills
...
```

For virtual-layout adapters, automatic sources use the [derived local root aliases](04a-devices-and-environment-bindings.md#directory-aliases):

```text
/environment/main-project/.agents/skills
/environment/reference-project/.agents/skills
/environment/operations/.agents/skills
...
```

Automatic local source IDs use `a13n-harness-ui:project:<alias>` in either layout. Changing between Host-preserving and virtual paths does not change precedence or source identity. A missing automatic Project or user Skill directory contributes no Skills. An unavailable, unroutable, or unreadable explicit root fails catalog preparation. Harness per-root and total catalog bounds apply independently of the number of mounted local roots; exceeding a bound fails rather than truncating an ambiguous catalog.

Plugin files use the whole-directory mount defined by [Skill and File Access](01b-content-plugin-repositories.md#skill-and-file-access), including editable subagent files. Skill sources resolve the manifest-declared subdirectory beneath that mount. Mount availability does not depend on selecting `skills`; catalog construction does. Plugin Skill sources are optional and skip invalid individual entries with diagnostics without hiding valid siblings.

All Skill sources use the Harness default of warning and skipping invalid individual entries while retaining valid siblings. Interactive catalog previews follow the same policy. Root availability requirements and catalog-size limits remain unchanged.

The catalog is prepared after initial Environment entry and frozen for the logical Harness Run. A mount added, replaced, or removed after preparation does not silently change it. Harness mount-incarnation checks reject a selected Skill whose route changes while it is being prepared or read. A later root or child Run reconstructs and rescans its own current source set.

## Interactive Skill References

`HarnessUiApp` exposes a bounded, credential-free Skill catalog projection for interactive completion. A draft or idle Thread preview uses its effective next-Run Agent, Thread-owned local roots, and Environment selection, including an explicit Run-only patch and invokes the same ordered Environment-routed source composition used for Run preparation. Preview does not create a Thread, persist a catalog, mutate a source, or claim that its observed provider generation will remain current. An active root operation instead projects only the complete typed catalog emitted at that Run's Skills freeze boundary. This detached snapshot follows the existing root-operation retention lifetime and is neither persisted nor held in a separate catalog cache. Child Thread/Run events cannot replace the root snapshot. Before freezing, the query fails with `skill_catalog_preparing`; it never rescans current configuration or labels a preview as active. An Agent without Skills publishes a known-empty active snapshot from its captured definition. Submit and steering without explicit Skill references perform no catalog lookup or Skill annotation.

Preview resolves the complete next-Run selection in memory, including a submitted Agent/configuration mutation, all explicit Environment patch axes, explicit clearing of the default mount, the Thread's durable coordination role, and captured Environment inheritance when continuing deferred work. For a draft or idle ordinary Thread in a Project, interactive preview may also accept an explicit `coordinator` preview flag so surfaces can project Coordinator-only built-in Skills while the user enables Coordinator mode prior to submission. Prompt submission and steering validation ignore preview flags and always validate against the Thread's durable role or the active Run's frozen catalog. Its short-lived Environment scope shares ordinary mount assembly, routing, permission ceilings, extensions, and source ordering. It owns temporary scratch storage and ephemeral provider scopes, joins cleanup on failure or cancellation, and borrows App-owned carriers without closing them. It neither reads nor publishes persisted Project Environment state or Session selections, touches durable Thread files, nor creates a missing optional user Skill directory.

The App accepts optional Skill references from adapters and validates each against the applicable fresh or active catalog before admitting a prompt or steering action. References from an older catalog are automatically resolved by name against the applicable catalog, including its current source precedence; a catalog or item fingerprint change alone does not reject input or require resubmission. References claiming the applicable catalog must still match its item identity. Missing, ambiguous, or duplicate names reject the input. Steering resolves only against the active Run's pinned catalog and does not refresh that Run's source set. The full-terminal CLI attaches references for dollar-prefixed names recognized by its completion catalog; unrecognized dollar-prefixed text remains ordinary prompt text.

A validated reference is an explicit request to use the named Skill for the current input. Both WebUI and TUI recognize exact whitespace-delimited `$name` occurrences independently within each authored text part; attachment boundaries never join partial names. In WebUI, a leading `/name` at the start of the input (word boundary, when `name` is not an advertised peer ACP command and exact-matches a Skill in the catalog) is also recognized as an explicit Skill reference while preserving unknown `/foo` paths and peer commands as plain text. Typing a complete recognized name and choosing completion have identical semantics. Unknown or incomplete names remain ordinary text. The editable draft and clipboard retain literal `$name` (or leading `/name`) text, not opaque attachment tokens or expanded instructions.

After catalog validation, the App preserves authored content and appends one model-visible `TextContent` wrapped in `<skill-selection source="harness-ui">...</skill-selection>`. This application-filled field identifies the resolved names, sources, and `SKILL.md` paths and requests reading the selected documents before following their relevant workflows, allowing reuse of complete reads still in context. For outbound ACP Runs on the local Full Control Host, built-in Skill paths resolve from `/environment/builtin-skills/...` (and `/environment/builtin-coordinator-skills/...` for Coordinator Threads) to their real Host absolute paths in both session `<available-skills>` instructions and `<skill-selection>`. Names are deduplicated in first-occurrence order; explicit programmatic references without literal occurrences follow in reference order. Submit and root steering share this preparation. The field has `display=False` and is excluded from authored long-text conversion. It is retained once with native input, not regenerated from a later catalog when history is restored.

The App records each resolved occurrence in that text part's `ContentMetadata.harness_ui.skills` as `{name, source_id, start, end}`. Offsets are half-open Unicode code-point positions, including the leading `$` or `/`, relative to that individual authored text part. These are submission-time provenance and presentation facts, not Skill revision locks or authorization. Existing composer source IDs and part indexes retain text/attachment ordering. Optimistic surfaces derive the same occurrence shape from the preview catalog; accepted/live and retained-history surfaces use App metadata rather than today's catalog. WebUI shows an unboxed puzzle icon and display name; TUI uses terminal emphasis without inserted characters. Renderers validate bounds and literal text before styling, preserve offsets when combining parts, and leave old messages without metadata plain. Long-text file replacement retains provenance but does not apply original offsets to its replacement label. Native history repair that loses content annotations cannot reconstruct reference styling.

Outbound ACP Threads enable the same canonical Skill sources (Project `.agents/skills`, installed Content Plugins, `~/.agents/skills`, Coordinator-only built-in Skills when the Thread role is `coordinator`, and release-owned built-in Skills) in the same precedence order for both interactive previews and active Runs. Active ACP Runs scan and freeze their `BoundSkillCatalog` at Run start and publish it for steering validation.

Selection does not replace or narrow the run-frozen catalog, suppress implicit routing to another available Skill, capture Skill bytes, mutate Capability configuration, grant Environment authority, or elevate instruction priority. The Agent reads `SKILL.md` through existing Environment tools; selection itself does not execute a workflow or inline document bodies. Raw dollar-prefixed text that has no resolved reference remains ordinary prompt text.

## Built-in Configuration Skill

The `a13n-harness-ui` wheel and sdist include the `harness-ui-configuration` Skill and the Harness UI user documentation for that release. The build combines a maintained operational guide with deterministic navigation derived from the documentation `meta.json` files, page front matter, and Markdown headings. The Skill contains page links and H2 topics; a separate reference index contains H2/H3 section line ranges in the bundled documents. Documentation remains authored under `docs/a13n-harness-ui/`; generated copies are not an independently maintained source. Rebuilding a wheel from the sdist requires neither the repository documentation tree nor a website build. Runtime discovery never generates or downloads these files.

When the Run's root Agent selects `skills`, Harness UI exposes only the packaged Skill tree through a non-default `builtin-skills` mount. Its aggregate path is `/environment/builtin-skills` in every Project path layout, including Host-path-preserving layouts: package references deliberately do not expose an installation-specific path. The source ID is `a13n-harness-ui:builtin-skills`. This source has the lowest precedence, so existing user, plugin, Project, and explicit sources retain their relative ordering and can override the built-in Skill by name. Interactive previews expose the same built-in source ID and logical path.

The mount uses the Host's Direct Local Provider with a Harness permission ceiling permitting only file inspection, reads, searches, and copy-source access. It grants no file mutation, shell, process, port, or output operations. It is stateless, does not publish Project Environment state, and does not copy files into a Project, user Skill directory, configuration tree, or remote Provider. It remains available without a Project and when the selected Project Provider is sandboxed or remote. An unavailable required built-in source fails preparation rather than silently dropping release-owned guidance.

The Skill routes configuration work through ordinary Environment file operations and existing validation facilities; it introduces no configuration mutation API or additional execution authority. Bundled documentation is available offline. References outside the bundled documentation subtree are identified as online references in the section index and can describe another release. Configuration acceptance, warnings, immutable active Runs, sticky selections, and restart-bound settings retain their existing contracts.

### Operation guidance

The same wheel and sdist include `harness-ui-operations`. Its generated `SKILL.md` indexes multiple verbatim Markdown sources: Harness owns usage guidance grouped by Toolset, excluding internal model prompts; Harness UI owns Thread inspection, coordination, and reporting guidance. Source-checkout builds copy only reference-bearing files from these owners into the release bundle; always-inline guidance stays in its runtime package and is excluded from the index. The sdist contains the complete generated index and references, so rebuilding it needs neither sibling package sources nor network documentation. Runtime IDs, selected tools and schemas, CodeAct catalogs, Environment mounts, and rosters remain generated runtime facts. For guidance pages rendered with `str.format` (`tool_search`, `subagents`, and `delegate`), reference parts contain no replacement fields; configured-name placeholders stay inline, and reference details name tools by role. Unformatted pages retain literal syntax such as brace glob alternatives.

For each independent root or child Run, Harness UI selects [file-backed guidance delivery](../a13n-harness/09-context-and-memory.md#file-backed-operational-guidance) when the root Agent selects `skills` and a `dynamic_environment` file reader with `view`. Capability-local file-tool selection and the Agent tool allowlist must both permit `view`. Otherwise, operational guidance remains inline. This choice does not enable Skills, file tools, or another mount, and does not replace the Toolset instruction switch. Core authority and execution rules remain inline in either mode.

Operation references use the explicit release-owned path `/environment/builtin-skills/harness-ui-operations`, independently of Skill-name resolution. Higher-priority same-name Skills retain their ordinary catalog precedence without retargeting those references. Reading a reference uses existing file tools and adds no separate loader or authorization surface.

### Coordinator Built-in Skills

The same wheel and sdist include read-only Coordinator workflow Skills (`coordinate-pair-design`, `coordinate-worktree-pr`, and `coordinate-parallel`) authored as package assets under `a13n_harness_ui/assets/coordinator_skills/`. When the Run's root Agent selects `skills` and the Thread role is `coordinator`, Harness UI exposes this directory through a separate read-only non-default `builtin-coordinator-skills` mount at `/environment/builtin-coordinator-skills` in every Project path layout, with source ID `a13n-harness-ui:builtin-coordinator-skills`.

Ordinary Threads, managed worker Threads, and delegated child Runs never mount or scan `builtin-coordinator-skills`. Because this source sits below `~/.agents/skills`, Content Plugins, Project `.agents/skills`, and explicit roots, higher-precedence sources can override these Skills by name.

## Dedicated User Skill Mount

When the root Agent for an independent Run selects `skills`, Harness UI resolves `~/.agents/skills` and creates that exact directory when absent. It ordinarily binds the directory as the non-default `user-skills` mount. A Host-path-preserving adapter assigns that mount's canonical resolved Host path as its aggregate root, so `<resolved-user-skills-root>/<name>/SKILL.md` uses the same address inside and outside the Agent. A virtual-layout adapter retains `/environment/user-skills/<name>/SKILL.md` as the aggregate route.

If a Host-path-preserving Project root is exactly the resolved user Skill root, Harness UI reuses that Project mount and does not create an equal `user-skills` route. The deterministic `a13n-harness-ui:user-skills` source remains present and targets the same aggregate root, while the Project source keeps its own identity and targets that root's `.agents/skills` child. This exception avoids ambiguous equal routes without weakening Project authority deliberately selected by the user.

This Skill binding adds only the exact `~/.agents/skills` directory, not `~`, `~/.agents`, or sibling user files. Separate Host bindings expose installed content, the selected configuration directory, and Thread files under their owning contracts.

The dedicated mount uses the release-owned Direct Local Provider with file operations only. Its Provider permissions and Harness permission ceiling allow read and write file operations, as explicitly selected for this user-owned Skill directory, but no shell, process, port, output, or arbitrary Host-path operation. It is fresh and stateless for each independent Run, is not the default working mount, and does not participate in Project Environment-state publication.

The `user-skills` mount is ordinarily present for every selected Project Environment profile because it is a separate Host-owned local mount. Exact equality with a Host-path-preserving Project root is the only omission. Selecting Sandbox, a remote profile, or another isolated Project profile does not copy the user Skill directory into that Provider; access remains routed through the dedicated Direct Local file-only mount, and Project commands cannot execute through it.

## Composition and Child Behavior

The immutable Run composition captures:

- the exact `skills` Capability configuration for every resolved Agent node;
- the captured Project roots and their stable mount order;
- the installed Content Plugin IDs, directory paths, and declared Skill paths; and
- the selected Capability implementation provenance.

It does not capture Skill document bytes or a discovered catalog. Fresh Agent reconstruction derives one deterministic aggregate-path source set from the installed built-in source, captured Project, plugin, and user roots plus the selected Environment profile, and Harness freezes the observed catalog after Environment entry. Plugin file edits remain on the installed local path and are observed when a later Run reconstructs and rescans that source.

A root Run injects the built-in and user Skill mounts only when its root Agent selects `skills`. A delegated child receives a separately prepared Environment and applies the same rule to the child Run's root Agent. A nested roster entry selecting `skills` does not broaden the parent's Environment before that child is independently admitted.

Outbound ACP uses the same catalog for Composer and explicit Skill selection. The session's `<available-skills source="harness-ui">` index omits the release-owned `harness-ui-operations` Skill from the built-in source because its native runtime tools are not available to the peer. Antigravity discovers `~/.agents/skills` and the first workspace's `.agents/skills` itself, so the index skips those two automatic sources for that preset. Built-in and Coordinator Skills, Content Plugin Skills, additional workspace roots, and explicit roots otherwise remain eligible. Other presets retain the automatic user and first-workspace sources.

## Failure Semantics

| Failure                                                                | Outcome                                                                   |
| ---------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| User Skill directory cannot be created or opened                       | Run preparation fails before model dispatch                               |
| Explicit root is outside current Environment routing                   | Skill catalog preparation fails explicitly                                |
| Automatic `.agents/skills` directory is absent                         | That source contributes no catalog items                                  |
| Captured plugin directory is missing or an individual Skill is invalid | Missing optional sources and invalid entries are skipped with diagnostics |
| Skill root exceeds a Harness scan bound                                | Catalog preparation fails without truncation                              |
| Duplicate Skill name                                                   | The deterministic source precedence selects one winner                    |
| Selected mount incarnation changes during preparation or use           | Harness reports a stale Skill catalog                                     |
| Skill document changes after the catalog is frozen                     | The active Run retains its frozen catalog provenance; a later Run rescans |
| Interactive Skill reference is stale or unavailable                    | Input admission rejects it and preserves the user's complete draft        |

## Compatibility

`skills` is a release-owned Harness UI Capability key backed by the public Harness `SkillsCapability`. Adding a new automatic source or changing source precedence changes observable Skill resolution and therefore requires a Harness UI specification and compatibility review. Harness Skill format and catalog validation remain owned by the Harness release selected by Harness UI.

## Invariants

01. Skills are Environment-routed files, not Harness UI managed resources; whole Content Plugins are managed catalog bundles.
02. Every explicit Skill root must resolve inside the current Run Environment.
03. All captured Project mounts contribute their conventional `.agents/skills` directory.
04. Every Content Plugin Skill source is a subdirectory of its plugin's read-write file mount with deterministic provenance and ordering.
05. `~/.agents/skills` is exposed through an exact Host-path-preserving Project mount when one already owns that root, otherwise through a dedicated read-write file mount: by its canonical Host path for Full Control, Sandbox, and other Host-preserving adapters, or by `/environment/user-skills` for virtual-layout adapters, never through the ambient Host home.
06. Capability omission creates no Skill catalog, built-in Skill mount, or dedicated user Skill mount; plugin-directory file access remains available.
07. One logical Run observes one frozen, deterministically ordered Skill catalog.
08. Root and child Runs prepare independent Skill sources and mount incarnations.
09. An interactive Skill reference is an exact current-input request over the applicable catalog, not a source mutation, catalog filter, content attachment, or authority grant.
10. Built-in Skills are read-only release-owned files with the same logical route across Project path layouts and lower precedence than every existing source.
