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

Add `expose-in-instructions: false` and one or more alternative triggers to the front matter:

```yaml
name: docs-release
description: Check documentation changes before release.
expose-in-instructions: false
triggers:
  - path: docs/**
  - shell: [site-cli, publish]
  - tool: mcp/linear/*
```

When a tool invocation matches, Harness pauses it and asks the model to read the relevant `SKILL.md` and review the call before continuing. A hidden skill keeps its normal read path. For a long file, `view` can read successive pages until EOF.

Set catalog and delivery defaults in Python:

```python
from a13n_harness.capabilities import SkillCatalogExposure, SkillGatePolicy, SkillsCapability

capability = SkillsCapability(
    exposure=SkillCatalogExposure(mode="untriggered"),
    gate=SkillGatePolicy(delivery="reject_and_inline"),
)
```

`untriggered` lists only skills without effective triggers. Use `all`, `none`, or `selected` for an explicit projection, and `overrides` to customize visibility and triggers by skill name. `reject_and_inline` supplies the full `SKILL.md` when one skill matches and its text fits; `reject` (the default) supplies read targets. The advisory review gate applies to request/response runs. Live realtime sessions use the same skill catalog and read tools without trigger pauses. Tool execution permissions remain separate from skill review.
