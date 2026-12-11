---
title: Skills
description: Import reusable SKILL.md packages from archives or GitHub repositories into Service workspaces, pin skill versions to agents, and choose publication modes.
---

Use a skill to give an agent reusable instructions and supporting files. The agent sees a short catalog entry and reads the relevant `SKILL.md` when needed. This page takes a release-notes skill from a local file to an agent run.

You need workspace `write` permission to import a skill and a [primary environment](environments.md) to load an imported workspace skill. Configure the [tools](tools.md) the workflow needs separately. See [Harness skills](../a13n-harness/skills.md) for the catalog and on-demand reading behavior.

## Built-in skills

To teach an agent Service operations, select **platform-operations** in its **Skills** section and save a revision. The agent-configuration fragment is:

```json
{"builtin_skills": ["platform-operations"]}
```

Enable the relevant [platform tools](tools.md#platform-tools) alongside the skill—selecting a skill provides procedural instructions, while toolsets grant execution permissions.

`GET /api/v1/builtin-skills` lists release-owned skills. In Console, open one to browse `SKILL.md`, references and the deployment catalog, preview source, or download its ZIP. Built-in skills update with the deployment; they have no workspace ID or independent revision history. The platform package includes `schemas/agent-config.json` and `instance/catalog.json`.

All agents, including custom copies and dynamic children, read selected built-in skills from read-only Host mounts at `/platform-skills` and `/platform-instance` through authorized file tools, requiring no primary environment. Imported workspace skills sync into the primary environment via `skill_sync`. Selected built-in and imported skills must have distinct declared names.

## Package format

Create a directory for the package and save this file as `SKILL.md`:

```markdown title="SKILL.md"
---
name: release-notes
description: Write release notes from a supplied list of merged pull requests.
---

# Release notes

1. Read the supplied pull-request titles and descriptions.
2. Group changes under Features, Fixes, and Maintenance; omit empty groups.
3. Write one concise bullet per change and include its supplied PR number.
4. Ask for missing source details instead of inventing changes or PR numbers.
```

From that directory, use Python 3 to create the ZIP:

```sh
python -m zipfile -c release-notes.zip SKILL.md
```

You can include supporting files and refer to them by relative path from `SKILL.md`. Put `SKILL.md` at the archive root or inside its only top-level directory. The document must be UTF-8 with YAML front matter containing `name` and `description`.

The declared name becomes the model-visible name and directory component. Use a portable name such as `release-notes`: at most 255 UTF-8 bytes, without separators, `.` or `..`, reserved device names or reserved filename characters.

| Package limit    | Maximum    |
| ---------------- | ---------- |
| Files            | 1000       |
| One file         | 8 MiB      |
| Expanded package | 32 MiB     |
| `SKILL.md`       | 256 KiB    |
| Relative path    | 1024 bytes |

Archive files must use relative paths and stored or deflate compression. Links and encrypted entries are rejected. The upload endpoint has a separate size limit: `objects.upload_bytes`, 1 MiB by default.

## Add a skill

1. Open **Skills → Import skill** in Console and choose `release-notes.zip`. You can also import a directory from a public GitHub repository.
2. Open the agent, select the imported skill, and save a revision. Saving pins the exact skill revision.
3. Start a conversation with a [primary environment](environments.md). Supply a few merged PR descriptions and ask the agent to use `release-notes`.
4. Inspect the run: the agent should read `SKILL.md` and produce grouped release notes from your supplied input.

For an HTTP integration, first [upload the ZIP](files-and-webhooks.md#uploads) and retain its returned `upload_id`. Send this body to `POST /api/v1/skills`, replacing `upl_...` with that ID:

```json
{"source": {"kind": "upload", "upload_id": "upl_..."}}
```

Alternatively, use this source body with your public repository, ref and directory:

```json
{"source": {"kind": "github", "repository": "owner/repo", "ref": "main", "path": "skills/release-notes"}}
```

Service reads GitHub anonymously and records the resolved commit. Omit `ref` for the default branch or `path` for the repository root. An optional `commit` requires an exact resolved commit; a mismatch returns `409 conflict` with reason `commit_mismatch`. Each GitHub request is bounded by `control.import_timeout`.

To check a source before creating the skill, send the same body to `POST /api/v1/skills/validate`. It returns the validated manifest—name, description, files, sizes, digest and resolved source—without storing the package. GitHub validation still uses the caller's upload budget.

Retain the created skill's `id` (`sk_...`) for URLs and agent configuration. Its resource name and description default to the package's front matter and can be overridden for display. The model-visible name always comes from the pinned `SKILL.md`; changing the display name does not rename the skill in the model's catalog.

## Revisions

To update the workflow:

1. Edit the package and import it through `POST /api/v1/skills/{skill_id}/revisions` with `{source, note?, make_default?}` and the skill's current `If-Match`.
2. Keep `make_default: true` (the default) to make new selections use it, or set `false` to stage a revision without changing the default.
3. Save a new agent revision selecting the desired skill revision. Existing agent revisions keep their old pins.
4. Run the same small task and inspect the new instructions and result.

An agent configuration selects `{"skill_id": "sk_...", "revision_id": "rev_..."}` in `skills`. Omit `revision_id` to pin the skill's current default when saving. A package identical to the current default returns that revision again with `201`; it creates no revision, regardless of `make_default`.

| Task                                     | API                                                                            |
| ---------------------------------------- | ------------------------------------------------------------------------------ |
| List revisions, newest first             | `GET /api/v1/skills/{skill_id}/revisions`                                      |
| Change the default                       | `POST /api/v1/skills/{skill_id}/revisions/{revision_id}/set-default`           |
| Download the ZIP                         | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/content`                |
| Read one packaged file                   | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/files/{path}`           |
| Edit display name, description or labels | `PATCH /api/v1/skills/{skill_id}`                                              |
| Find agents that pin the skill           | `GET /api/v1/agents?skill_id=sk_...`; add `skill_revision_id` for one revision |

Skill lists support `label`, `q`, `archived` and `source` filters; `source` describes the default revision. Archive a skill to stop new agent revisions from selecting it. Existing pins continue working; unarchive restores editing and selection. Different workspace skills may declare the same name, but one agent's selected skill revisions must declare distinct names.

## Configure catalog visibility and review

When an agent uses many specialized skills, keep tool- or CLI-bound skills out of the initial prompt and trigger a review checkpoint when a matching call occurs.

### Configure in Console

Open an agent's **Skills** section to manage both agent-wide policy and per-skill triggers without writing raw tool IDs:

1. Expand **Prompt visibility & review** to choose the catalog projection (`Follow each skill`, `Show all skills`, `Hide triggered skills`, or `Hide all skills`) and review delivery (`Pause and link SKILL.md`, `Pause and inline short SKILL.md` with max size, or `Off`).
2. Click **Configure** on any workspace or built-in skill row to override its prompt visibility and trigger rules (`Use skill defaults`, `Disable triggers`, `Add to skill defaults`, or `Replace skill defaults`).
3. Add rules by **Tool** (a tool, toolset, connection, or configured proxy group under **Tool Search groups**), **Command** (executable plus optional literal subcommands), or **File path** (`docs/**`).

### Pair skills with CLI binaries and MCP connections

[Add `expose-in-instructions` and `triggers` to `SKILL.md`](../a13n-harness/skills.md#show-skills-on-demand) for portable defaults such as CLI commands (`- shell: [site-cli, publish]`, `- shell: [site-cli, build]`) or repository paths (`- path: docs/**`). Service records those defaults in the immutable skill revision manifest on import.

In Service, attached MCP connections identify their tools by workspace `connection_id` (`mcp/<connection_id>/*` for MCP servers, `tool/<connection_id>/*` for connectors), independent of display prefixes or Tool Search proxy mode. Keep shared `SKILL.md` packages connection-agnostic, then bind the workspace connection on the agent's `skills` entry with `trigger_override`:

```json
{
  "connection_tools": [
    {"connection_id": "conn_01JLINEAR"}
  ],
  "skill_policy": {
    "instruction_catalog": "untriggered",
    "gate_mode": "reject_and_inline",
    "max_inline_bytes": 12000
  },
  "skills": [
    {
      "skill_id": "sk_01JRELEASE",
      "expose_in_instructions": false,
      "trigger_override": {
        "mode": "append",
        "rules": [
          {"kind": "tool", "tool_id": "mcp/conn_01JLINEAR/*"}
        ]
      }
    }
  ]
}
```

With `"mode": "append"`, the agent keeps the package's declared CLI and path triggers and adds the workspace's Linear MCP connection on top. Use `"inherit"` to follow the package defaults, `"none"` to disable triggers for this agent, or `"replace"` to supply an explicit rule list.

To cover several related tools in one rule, define a custom Tool Search proxy group and use `{"kind": "tool_group", "group": "site-release"}`. If you reuse the same group name across installations, put `- tool_group: site-release` alongside your `shell` rules in the package. A narrow group usually matches one or two skills per call; a single short match can be inlined without another read. Binding dozens of skills to the same group adds review rounds and can exceed the checkpoint's read-target budget.

Each skill supports up to 128 effective triggers. Use `skill_policy.max_blocks_per_skill` (default 4) or `skill_policy.max_skills_per_checkpoint` (default 8) to tune review; both accept integers from 1 through 32. For built-in skills, place `expose_in_instructions` and `trigger_override` under `skill_policy.builtin_overrides` keyed by the selected skill name. A single Run can replace `skill_policy` through `options.overrides`. Review checkpoints return `skill_review_required` with `executed: false` before tool approval and execution, letting the agent inspect the guidance and decide whether to reissue or adjust its call.

## Runtime synchronization

<span id="shared-directories"></span> <span id="isolated-packages"></span> <span id="override-one-run"></span> <span id="publication-and-cleanup"></span>

Service admits up to 2,048 workspace and built-in skills combined per Agent by default. Set `A13N_CONTROL__MAX_AGENT_SKILLS` to raise that limit (up to 10,000). Use `instruction_catalog: "untriggered"` or `"none"` to keep the initial prompt small.

For a large, stable catalog, bake packages into the primary Environment image or mount a prepared volume at the shared skill root. Set `skill_sync` to `{"mode": "shared", "overwrite": false, "cleanup": false}` so Service checks directories in batches and fetches archives only for missing skills. Use a persistent volume with `{"mode": "isolated"}` when Agents need exact revisions side by side; a warm cache reuses the selected packages. See [Skill publication](skill-publication.md) for paths and cache settings.

Service builds the root conversation's catalog from revision manifests before inference. `environment_preparation: "warmup"` can overlap starting the Environment instance with model inference; the first dependent operation opens its connection and waits for skill publication. Pre-baking or warming the package cache reduces that first-use cost.
