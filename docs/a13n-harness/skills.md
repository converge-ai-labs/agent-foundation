---
title: Discover and use Skills
sidebarTitle: Skills
description: Package reusable SKILL.md procedures, scan workspace and organization skill directories, and control per-run skill exposure in Harness.
---

A **Skill** packages reusable instructions and supporting assets in `.agents/skills/<name>/SKILL.md`. `SkillsCapability()` injects the catalog of available skill names and descriptions into model instructions, and `DynamicEnvironmentCapability` lets the Model read `SKILL.md` on demand via `view`.

## Add a Skill and run it

<span id="add-a-skill"></span>

Place YAML front matter (`name`, `description`) above the procedure body in `.agents/skills/<name>/SKILL.md`:

```markdown title=".agents/skills/code-review/SKILL.md"
---
name: code-review
description: Review a code change for correctness and maintainability.
---

# Code review

Report findings with file paths.
```

Attach `SkillsCapability()` and `DynamicEnvironmentCapability(...)` when building the Agent, and optionally restrict which discovered skills are bound to a Run via `RunBindings.skill_selection`:

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.capabilities import SkillsCapability
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

agent = HarnessBuilder().build(
    AgentSpec(model="openai-responses:gpt-5"),
    output_type=str,
    capabilities=(
        SkillsCapability(),
        DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
    ),
)

result = await agent.run(
    "Review the latest diff.",
    environment=workspace_source,  # see Environments: PreparedSource
    bindings=RunBindings.embedded(skill_selection=frozenset({"code-review"})),
)
```

| `RunBindings.skill_selection` | Bound catalog                                                |
| ----------------------------- | ------------------------------------------------------------ |
| `None` (default)              | All discovered skills after duplicate resolution             |
| Non-empty `frozenset`         | Only the named skills (`skill_selection_unknown` if missing) |
| `frozenset()`                 | No bound skills                                              |

## Add organization sources and materializers

Append shared skill roots (`FileSkillSource`) or pre-discovery `SkillMaterializer` hooks via `SkillManager`:

```python
from a13n_harness.capabilities import FileSkillSource, SkillManager, SkillsCapability

manager = SkillManager.default(
    additional_sources=(
        FileSkillSource("organization", ("/environment/shared/skills",), required=True),
    )
)
capability = SkillsCapability(manager)
```

Later sources win duplicate skill names by default (pass `SkillsPolicy(conflict="error")` to reject duplicates).

## Scan catalogs from Host code

- **Direct `FileOperator`:** `await manager.scan(files=files)` returns `tuple[SkillCatalogItem, ...]`.
- **Entered `BoundEnvironment`:** `catalog = await manager.scan_environment(environment=env)` returns a `BoundSkillCatalog`; call `catalog.require_current(env)` before reusing resolved paths after async work.

## Show skills on demand

When an agent carries many specialized skills, keep tool-bound procedures out of the initial prompt and trigger a review only when the agent calls a matching tool or command.

Add `expose-in-instructions: false` and one or more `triggers` entries to `SKILL.md` front matter. Multiple entries use **OR** semantics—any matching rule pauses execution so the model can read `SKILL.md` and review its call before continuing:

```markdown title=".agents/skills/site-release/SKILL.md"
---
name: site-release
description: Build and publish documentation releases safely with site-cli.
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
  - shell: [site-cli, build]
  - path: docs/**
  - tool: mcp/linear/*
---

# Site release

Run preflight checks before publishing and link the release issue in Linear.
```

Once the model reads the complete `SKILL.md` (across one or more `view` pages to EOF, `read_skill`, or an inline review return), all triggers for that skill pass while the document remains in the active model context. Hidden skills keep their ordinary read path, widened Markdown `view` budget, and cold-start retention.

### Shell command triggers

A `shell` trigger matches calls to `environment.shell_exec` by executable basename and an optional literal subcommand prefix (up to four tokens). You can write either a list (`[site-cli, publish]`) or a space-separated string (`site-cli publish`), and list multiple `- shell:` entries to cover several subcommands.

| Command in `shell_exec`                   | Matches `shell: [site-cli, publish]` | Notes                                                                  |
| ----------------------------------------- | ------------------------------------ | ---------------------------------------------------------------------- |
| `site-cli publish --prod`                 | Yes                                  | Exact executable and subcommand prefix                                 |
| `TOKEN=1 /usr/local/bin/site-cli publish` | Yes                                  | Strips leading env assignments and directory paths                     |
| `cd web && env -- site-cli publish 2>&1`  | Yes                                  | Splits unquoted `&&`/`\|`/`;`/newlines and ignores redirections        |
| `site-cli build`                          | No                                   | Different subcommand (add `- shell: [site-cli, build]` to cover it)    |
| `site-cli --verbose publish`              | No                                   | Global flag appears before `publish` (use `- shell: site-cli` instead) |
| `echo "site-cli publish"`                 | No                                   | Quoted string argument                                                 |
| `cat <<'EOF'\nsite-cli publish\nEOF`      | No                                   | Here-doc body lines are skipped                                        |
| `sh -c "site-cli publish"`                | No                                   | Wrapper/subshell strings are not expanded                              |

If a CLI often takes global flags before subcommands, or one skill covers the entire binary, omit the subcommand (`- shell: site-cli`). Because hidden CLI skills are omitted from `<available-skills>`, pair them with a short discovery note (for example, listing installed CLIs in the agent's instructions or a small overview skill) so the model knows the binary exists.

### MCP tools, prefixes, and Tool Search proxy

A `tool` trigger matches a tool's canonical permission identity (`tool_id`), which stays stable regardless of display wrappers:

- **Built-in tools:** dot-separated namespaces such as `filesystem.edit` or `filesystem.*`.
- **MCP servers:** `mcp/<source_id>/<tool_name>` or `mcp/<source_id>/*`, where `<source_id>` is the `MCPServer.id` (for example, `MCPServer(id="linear")` produces `mcp/linear/create_issue`).
- **Function or connector toolsets:** `tool/<source_id>/<tool_name>` or `tool/<source_id>/*`.

Two common setups work transparently without changing trigger rules:

- **Prefixed or renamed MCP tools:** Wrapping an MCP toolset in `PrefixedToolset` or `RenamedToolset` changes only the model-facing name (`lin_create_issue`). Harness strips those standard wrappers when resolving `tool_id`, so `- tool: mcp/linear/*` still matches. For a custom wrapper that renames tools, wrap the source in `ToolIdentityToolset` beforehand. If the upstream MCP server itself returns prefixed names in `tools/list`, match that upstream name or use `mcp/<source_id>/*`.
- **Tool Search proxy (`ToolSearchCapability`):** Target the underlying tool (`mcp/linear/*`), omitting the outer proxy envelope (`call_tool`). Read-only discovery calls (`discover_tools`, `describe_tool`) run uninterrupted; when the model invokes `call_tool` for a matching target, Harness runs the review gate on the target and returns the structured review checkpoint directly through `call_tool`. The same boundary applies inside `CodeActCapability`.

Because MCP schemas and Tool Search already advertise available tools, hiding MCP operational skills (`expose-in-instructions: false` or `mode="untriggered"`) saves prompt tokens with no loss of discoverability.

### Configure exposure and delivery in Python

Configure agent-wide projection, delivery mode, and per-skill overrides on `SkillsCapability`:

```python
from a13n_harness.capabilities import (
    ShellCommandTrigger,
    SkillCatalogExposure,
    SkillGatePolicy,
    SkillOverride,
    SkillsCapability,
    SkillTriggerOverride,
    ToolTrigger,
)

capability = SkillsCapability(
    exposure=SkillCatalogExposure(mode="untriggered"),
    gate=SkillGatePolicy(delivery="reject_and_inline", max_inline_bytes=12_000),
    overrides={
        "site-release": SkillOverride(
            trigger_override=SkillTriggerOverride(
                mode="append",
                rules=(
                    ShellCommandTrigger(kind="shell_command", executable="site-cli", subcommands=("preview",)),
                    ToolTrigger(kind="tool", tool_id="mcp/linear/*"),
                ),
            ),
        ),
    },
)
```

- **Exposure modes:** Omit `mode` (`None`) to respect each skill's `expose-in-instructions` field; pass `untriggered` to show only skills with no effective triggers, or `all`, `none`, or `selected` (`names=...`) for an explicit projection.
- **Delivery modes:** `reject` (default) pauses execution and returns the `SKILL.md` path for `view`/`read_skill`; `reject_and_inline` includes the full `SKILL.md` in the review checkpoint when a single skill matches and fits within `max_inline_bytes` (up to `20,000` bytes); `off` disables trigger pauses.
- **Override modes:** Each per-skill `trigger_override` chooses `inherit` (default), `none` (clear triggers), `replace`, or `append` (deduplicated, up to 16 triggers per skill).

The review checkpoint reports `code: "skill_review_required"` and `executed: false`, reminding the model that the pause is for verification and supporting-file checks before deciding whether to reissue or adjust the call. Trigger pauses apply to request/response runs; Live realtime sessions keep the same skill catalog and read tools without trigger pauses. Tool execution permissions stay independent of skill review and run only after skill review succeeds.
