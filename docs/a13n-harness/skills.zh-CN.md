---
title: 发现并使用技能（Skills）
sidebarTitle: 技能（Skills）
description: 封装可复用的 SKILL.md 流程包，扫描工作区与组织级技能目录，并按运行精细控制技能暴露范围。
---

**Skill** 将可复用的操作流程与配套资料封装在 `.agents/skills/<name>/SKILL.md` 目录中。`SkillsCapability()` 向模型指令注入可用技能的名称与简介目录，配合 `DynamicEnvironmentCapability` 的文件读取工具（`view`），模型可按需加载所需流程正文。

## 添加并运行技能

<span id="add-a-skill"></span>

在 `.agents/skills/<name>/SKILL.md` 顶部编写 YAML 前置元数据（`name`、`description`）及流程正文：

```markdown title=".agents/skills/code-review/SKILL.md"
---
name: code-review
description: Review a code change for correctness and maintainability.
---

# Code review

Report findings with file paths.
```

构建智能体时挂载 `SkillsCapability()` 与 `DynamicEnvironmentCapability(...)`，并可通过 `RunBindings.skill_selection` 按运行限制可见技能：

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
    environment=workspace_source,  # 见运行环境：PreparedSource
    bindings=RunBindings.embedded(skill_selection=frozenset({"code-review"})),
)
```

| `RunBindings.skill_selection` | 绑定的技能目录                                               |
| ----------------------------- | ------------------------------------------------------------ |
| `None`（默认）                | 绑定去重后的全部已发现技能                                   |
| 非空 `frozenset`              | 仅绑定指定名称的技能（缺失时抛出 `skill_selection_unknown`） |
| 空集合 `frozenset()`          | 不绑定技能                                                   |

## 添加组织级来源与前置物化器

通过 `SkillManager` 追加共享目录（`FileSkillSource`）或扫描前物化钩子（`SkillMaterializer`）：

```python
from a13n_harness.capabilities import FileSkillSource, SkillManager, SkillsCapability

manager = SkillManager.default(
    additional_sources=(
        FileSkillSource("organization", ("skills",), alias="shared", required=True),
    )
)
capability = SkillsCapability(manager)
```

每个来源只扫描一个挂载。本例从 `shared` 工作目录下的 `skills/` 读取技能。省略 `alias` 时使用默认挂载。同名技能默认以后声明的来源为准（传入 `SkillsPolicy(conflict="error")` 可改为遇到重名报错）。

## 在宿主代码中直接扫描技能目录

- **直接扫描 `FileOperator`：** 调用 `await manager.scan(files=files)` 返回 `tuple[SkillCatalogItem, ...]`。
- **扫描已进入的 `BoundEnvironment`：** 调用 `catalog = await manager.scan_environment(environment=env)` 返回 `BoundSkillCatalog`；跨越异步等待再次消费路径前请调用 `catalog.require_current(env)` 校验新鲜度。

## 按需展示技能

当智能体挂载了大量专用技能时，可以将绑定具体工具或命令的流程从首轮提示词中隐藏，只在模型调用匹配的工具或命令时触发执行前审阅。

在 `SKILL.md` 的 front matter 中添加 `expose-in-instructions: false` 和一条或多条 `triggers` 规则。多条规则之间为\*\*或（OR）\*\*关系，命中任意一条都会暂停执行，提示模型先读取 `SKILL.md` 核对调用后再决定是否重发或调整：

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
  - tool_group: site-release
---

# Site release

Run preflight checks before publishing and link the release issue in Linear.
```

模型完整读取 `SKILL.md` 后（包括单次读取、分页 `view` 读到末尾、`read_skill` 或内联审阅返回），只要正文仍保留在当前有效上下文中，该技能的所有触发规则都会直接放行。隐藏技能仍保留原有读取路径、加宽的 Markdown `view` 预算以及冷启动保留标记。

### Shell 命令触发规则

`shell` 规则针对 `environment.shell_exec` 调用，按可执行文件基名和可选的字面子命令前缀（最多 4 个 token）匹配。支持列表写法（`[site-cli, publish]`）或空格分隔写法（`site-cli publish`），也可以写多条 `- shell:` 覆盖多个子命令。

| `shell_exec` 中的命令                     | 是否命中 `shell: [site-cli, publish]` | 说明                                                             |
| ----------------------------------------- | ------------------------------------- | ---------------------------------------------------------------- |
| `site-cli publish --prod`                 | 是                                    | 命中命令基名与子命令前缀                                         |
| `TOKEN=1 /usr/local/bin/site-cli publish` | 是                                    | 自动剥离前置环境变量赋值与目录路径                               |
| `cd web && env -- site-cli publish 2>&1`  | 是                                    | 按引号外 `&&`/`\|`/`;`/换行拆段，跳过重定向                      |
| `site-cli build`                          | 否                                    | 子命令不同（增加一条 `- shell: [site-cli, build]` 即可覆盖）     |
| `site-cli --verbose publish`              | 否                                    | 全局参数位于 `publish` 之前（改写 `- shell: site-cli` 即可覆盖） |
| `echo "site-cli publish"`                 | 否                                    | 引号内的字符串参数                                               |
| `cat <<'EOF'\nsite-cli publish\nEOF`      | 否                                    | 跳过 here-doc 正文内容                                           |
| `sh -c "site-cli publish"`                | 否                                    | 词法匹配不展开子 shell 或动态字符串                              |

如果某个 CLI 经常把全局选项写在子命令前面，或者整个命令行工具只对应一个技能，直接省略子命令写成 `- shell: site-cli` 更稳妥。隐藏后的 CLI 技能不会出现在 `<available-skills>` 目录中，建议在智能体指令或轻量总览技能中简短列出环境预装的 CLI 名称，让模型知道该命令可用。

### MCP 工具、前缀与 Tool Search 代理

`tool` 规则匹配工具稳定的规范权限标识（`tool_id`），与展示给模型的工具名解耦：

- **内置工具**：点分命名空间，如 `filesystem.edit` 或 `filesystem.*`。
- **MCP 服务器**：`mcp/<source_id>/<tool_name>` 或 `mcp/<source_id>/*`，其中 `<source_id>` 为 `MCPServer.id`（例如 `MCPServer(id="linear")` 对应 `mcp/linear/create_issue`）。
- **函数或连接器工具集**：`tool/<source_id>/<tool_name>` 或 `tool/<source_id>/*`。

两种常见包装方式均无需修改触发规则：

- **带前缀或重命名的 MCP 工具**：用 `PrefixedToolset` 或 `RenamedToolset` 包装后，模型看到的名称会变化（如 `lin_create_issue`），但 Harness 解析 `tool_id` 时会自动剥离这些标准包装，`- tool: mcp/linear/*` 依然生效。如果使用自定义 `WrapperToolset` 改名，请在改名前先套一层 `ToolIdentityToolset` 固定原始标识；若上游 MCP 服务端在 `tools/list` 中直接返回带前缀的名称，则按服务端返回名匹配或直接使用 `mcp/<source_id>/*`。
- **Tool Search 代理模式（`ToolSearchCapability`）**：规则直接填写目标工具自身的 `tool_id`（如 `mcp/linear/*`），无需填写外层代理入口 `call_tool`。只读发现调用（`discover_tools`、`describe_tool`）不受影响；当模型通过 `call_tool` 调用目标工具时，Harness 在目标工具边界执行审阅门控，并将结构化审阅结果直接透传回 `call_tool`。`CodeActCapability` 内部调用同样适用此边界。

使用 `- tool_group: site-release` 匹配 [Tool Search](tool-search.md) 代理组中名为 `site-release` 的所有目标工具。组名区分大小写，须以 ASCII 字母开头，共 1–32 个 ASCII 字母、数字、下划线或连字符，且不能包含 `__`。可以用一个小组涵盖同一流程的函数工具或 MCP 工具，再用独立的 `shell` 规则覆盖相关 CLI 命令。尽量让一次调用只匹配一两个技能：只匹配一个短技能时，`reject_and_inline` 可省去一次读取。过宽的分组可能匹配几十个技能，增加审阅轮次，并超出检查点可列出的读取目标数。

### 在 Python 中配置展示与交付策略

通过 `SkillsCapability` 统一配置目录展示模式、审阅交付方式及按技能名的覆盖规则：

```python
from a13n_harness.capabilities import (
    ShellCommandTrigger,
    SkillCatalogExposure,
    SkillGatePolicy,
    SkillOverride,
    SkillsCapability,
    SkillTriggerOverride,
    ToolGroupTrigger,
    ToolTrigger,
)

capability = SkillsCapability(
    exposure=SkillCatalogExposure(mode="untriggered"),
    gate=SkillGatePolicy(delivery="reject_and_inline", max_inline_bytes=12_000),
    overrides={
        "site-release": SkillOverride(
            trigger_override=SkillTriggerOverride.append(
                ShellCommandTrigger.command("site-cli preview"),
                ToolTrigger(tool_id="mcp/linear/*"),
                ToolGroupTrigger(group="site-release"),
            ),
        ),
    },
)
```

- **展示模式（`exposure`）**：省略 `mode`（`None`）时遵循各技能的 `expose-in-instructions` 声明；`untriggered` 仅列出没有生效规则的技能；也可用 `all`、`none` 或 `selected`（配合 `names=...`）显式指定展示范围。
- **交付模式（`gate.delivery`）**：默认 `reject` 暂停调用并返回 `SKILL.md` 路径供 `view`/`read_skill` 读取；`reject_and_inline` 在只匹配单个技能且全文不超过 `max_inline_bytes`（上限 `20,000` 字节）时直接内联正文；`off` 关闭触发暂停。
- **按技能覆盖（`overrides`）**：`trigger_override.mode` 支持 `inherit`（默认继承）、`none`（清空规则）、`replace`（替换）与 `append`（追加并去重，单技能最多 128 条）。`SkillGatePolicy` 还可设置单次运行中每个技能触发暂停的次数（`max_blocks_per_skill`，默认 4）和每个检查点列出的读取目标数（`max_skills_per_checkpoint`，默认 8）。

命中的调用会成功返回技能审阅检查点，标记为 `code: "skill_review_required"` 和 `executed: false`。模型读取列出或内联的 `SKILL.md`，按需补读配套资料，再重发或调整调用。调用继续时仍须通过工具权限检查。Live 实时会话保留技能目录和读取工具，不触发暂停。

在 CodeAct 中，命中的嵌套调用会停止当前脚本，返回 `paused_for_skill_review`。之前或并行启动的调用可能已经生效；请根据 `completed_calls` 和技能指引判断后续工作。`run_code` 会重置交互式解释器，显式存储的值会保留。

## 扩展技能目录

`SkillsPolicy.max_skills` 默认为 2,048，上限为 10,000。`SkillManager.default(policy=...)` 将同一限制用于工作空间根目录的扫描，且至少允许 256 个条目，为 `README.md` 等文件留出空间。可以用 `SkillCatalogExposure(mode="untriggered")` 精简提示词，也可以只展示明确选择的少量技能。如果宿主已校验技能包清单，可通过 `ManifestSkillSource` 复用目录条目，并在挂载打开时准备好文件：

```python
from a13n_harness.capabilities import SkillCatalogExposure, SkillsCapability, SkillsPolicy
from a13n_harness.capabilities.skills import ManifestSkillSource, SkillCatalogItem, SkillManager

source = ManifestSkillSource(
    source_id="organization",
    roots=("org-skills",),
    items=(
        SkillCatalogItem(
            name="site-release",
            description="Release the documentation site.",
            path="org-skills/site-release",
        ),
    ),
)
capability = SkillsCapability(
    manager=SkillManager((source,), policy=SkillsPolicy(max_skills=5_000)),
    exposure=SkillCatalogExposure(mode="untriggered"),
)
```

对于完全隐藏技能目录、从环境读取技能的 Agent，可设置 `SkillsPolicy(max_skills=5_000, preparation="background")` 和 `SkillCatalogExposure(mode="none")`，并且不设置显式展示技能的覆盖项或 MCP 技能服务器。扫描和触发器准备与首轮模型请求并行；首个工具调用会等待准备完成，准备失败时工具不会执行。纯文本响应可以直接结束，无需等待目录。如果要在提示词中展示技能，或需要在推理前发现准备错误，请保留默认的 `eager` 模式。
