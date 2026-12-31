---
title: 智能体与子智能体
description: 定义自定义 YAML 智能体与轻量级 Markdown 子智能体角色，定制提示词、继承或独立模型以及精细的工具权限。
---

**Agent**（`agents/*.yaml`）将模型、指令、能力与可选子智能体组合在一起。建议先创建一个根智能体并跑通，再按需添加内置、动态或自定义子智能体来委派专项任务。

## 通过文件创建智能体

运行 `a13n-harness-ui config path` 找到配置目录（通常为 `~/.a13n-harness-ui/`）。

1. **创建模型**（或直接复用[初始化向导](setup.md)已生成的模型 ID）：

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  env: OPENAI_API_KEY
```

2. **在 `agents/coder.yaml` 中创建根智能体：**

```yaml title="agents/coder.yaml"
schema_version: "1"
kind: agent
id: agent-coder
name: Coding agent
model: model-primary
instructions: |
  Make focused changes. Read the relevant code first, validate the changed
  behavior, and report the result.
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
subagents: []
```

3. **校验并启动：**

```console
a13n-harness-ui config validate
cd /absolute/path/to/your-repository
a13n-harness-ui --agent agent-coder
```

如需设为默认智能体，在 `a13n-harness-ui.yaml` 中设置 `defaults: {agent: agent-coder}`。

## 添加外部 ACP Agent

在 WebUI 设置向导中展开 **外部 CLI 智能体（ACP）**，选择 Antigravity、Claude Code、Codex 或其他预设。也可以从 **设置 → 智能体** 添加，或在终端运行 `a13n-harness-ui setup`。要使用 `agy acp`，请先在 Harness UI 主机上安装 [Antigravity CLI](https://antigravity.google/docs/getting-started?tab=cli)。

对于 Claude Code 和 Codex，Harness UI 优先使用主机 `PATH` 上已安装的适配器。看到 **可通过 npx 启动** 时，点击 **检查连接**。首次检查可能需要下载适配器，耗时几分钟。两个适配器都自带底层 CLI；Claude Code 适配器要求 Node.js 22 或更高版本。

| 预设                                                                   | 在 Harness UI 宿主机上安装适配器                       | ACP 可执行文件     |
| ---------------------------------------------------------------------- | ------------------------------------------------------ | ------------------ |
| [Claude Code](https://github.com/agentclientprotocol/claude-agent-acp) | `npm install -g @agentclientprotocol/claude-agent-acp` | `claude-agent-acp` |
| [Codex](https://github.com/agentclientprotocol/codex-acp)              | `npm install -g @agentclientprotocol/codex-acp`        | `codex-acp`        |

如已安装 `@zed-industries` 旧版适配器，请替换为上表中的包。新旧版本的可执行文件同名，`PATH` 上的旧版本仍会优先于 `npx`。如果资源通过自定义命令启动旧包，可以更新该命令，或清除它以恢复预设发现。按连接检查提示登录。检查或登录耗时过长时，可以点击 **取消**，再点击 **重新检查** 查看 CLI 当前的连接状态。终端登录命令应在运行 Harness UI 的宿主机上执行；Windows 上请使用 PowerShell。如果适配器的终端登录需要额外的环境变量，请按适配器自己的指引登录。

新版 Claude Code 适配器遵循 Claude 自身的项目指令设置。如果项目同时有 `CLAUDE.md` 和 `AGENTS.md`，可在 `CLAUDE.md` 中添加 `@AGENTS.md`，让 Claude 同时读取两份指令。

## 设置外部 ACP Agent 的默认选项

在 WebUI 的 **设置 → 智能体** 中打开已保存的 ACP Agent，点击 **默认选项** 下的 **加载选项**。选项来自默认项目的工作目录；即使主机连接检查要求登录，项目也可以提供自己的凭据。切换模型会刷新思考级别等相关选项。选择 **Agent 默认值**可移除对应设置，然后保存。

也可以直接编辑 `acp_agents/` 下资源文件中的 `default_options`。键和值都使用 Agent 提供的标识符，例如：

```yaml
default_options:
  mode: plan
```

这些默认选项用于 WebUI 和终端中的新会话，也适用于为工作线程启动的会话。某个聊天单独设置的选项优先生效；已发送过消息的聊天继续使用自己的已保存选项。如果 Agent 不再提供某个已配置的值，新会话就沿用 Agent 当前的选项值。

## 内置子智能体

Harness UI 内置三个辅助角色，在**根配置文件**（`a13n-harness-ui.yaml`）中按需启用：

| 名称            | 职责                           |
| --------------- | ------------------------------ |
| `explorer`      | 定位代码实现并返回精确文件引用 |
| `code-reviewer` | 审查变更并报告实质性缺陷       |
| `executor`      | 完成边界清晰的具体子任务       |

```yaml title="a13n-harness-ui.yaml"
subagents:
  include: [explorer, code-reviewer]
```

内置子智能体继承父智能体的模型、能力与可见工具，可通过 `a13n-harness-ui config subagents` 查看目录。若只想为单个智能体挂载某个内置角色，可在该智能体的 `subagents` 列表中添加 `- markdown: subagent-builtin-explorer`。

## 动态子智能体与结果回传

启用 `spawn_subagent` 后，根对话可以按需创建使用当前对话模型的叶子子智能体：

```yaml title="a13n-harness-ui.yaml"
subagents:
  dynamic:
    enabled: true
```

- 即使 `agent_creation.allowed_models` 为空，预先配置的子智能体和动态子智能体也可以使用父智能体当前运行所用的模型。要允许其他模型，将其 ID 添加到 `allowed_models`。如果希望 `spawn_subagent` 未指定 `model` 时使用其他模型，将 `agent_creation.default_model` 设为列表中的一个 ID。
- 在模型或智能体的**适用任务**中填写它擅长的工作。父智能体为动态子智能体选模型，或委派给预先配置的智能体时，可以参考这份说明。
- 动态子智能体继承父级工具与环境，以全新历史启动，完成后自动回传结果。
- 主智能体可通过 `subagent_info`、`wait_subagent`、`steer_subagent` 与 `resume_subagent` 管理运行中的子任务。

## 编写 Markdown 子智能体

在**设置 → 智能体 → Markdown 子智能体**中添加或打开子智能体，填写名称、描述和指令。子智能体沿用父智能体的模型和能力；可在**高级**中限定它能使用的工具。编辑器将内容保存到 `subagents/*.md`，也可以直接创建文件：

```markdown title="subagents/investigator.md"
---
name: investigator
description: Trace a bounded repository question and report evidence.
instruction: Use for focused read-only discovery before implementation.
tools: [glob, grep, ls, view]
---

Find the relevant implementation and tests. Return exact file paths and explain
how the pieces connect. Do not modify files.
```

在 `agents/coder.yaml` 中引用：

```yaml
subagents:
  - markdown: subagent-investigator
```

## 将已有智能体引用为子智能体

当子智能体需要独立的模型、能力或 MCP 服务器时，将其定义为普通 `agents/*.yaml` 文件并按 ID 引用（名称与指令由该智能体文件本身提供）：

```yaml title="agents/coder.yaml"
subagents:
  - agent: agent-specialist
```

## 指令与引导文件

- **`instructions`：** 在智能体 YAML 中定义。
- **全局 `AGENTS.md`：** 在**设置 → 智能体 → 全局指令**中创建或编辑配置目录下的 `AGENTS.md`。这些指令适用于根对话和子对话。
- **项目 `AGENTS.md`：** 从当前工作区根目录自动发现。

## 工具搜索分组

在**设置 → 智能体**中选择原生智能体，展开**工具分组**。添加分组，描述适用场景，再选择 MCP 服务器、插件或能力。在**工具搜索**中开启按需搜索后，智能体会在需要时加载工具定义。这些设置保存在智能体文件的 `tool_search` 下。

要对宿主工具分组，在**宿主工具**中选择**浏览器**或**计划**。每个类别需要独立分组，不能混入其他来源。只有能使用这些工具的根运行才会显示该分组。例如，`tool_search.groups.web: {description: Browser automation, host: browser}` 将浏览器工具归入 `web`；如果智能体显式配置了 `tools` 白名单，请使用 `web__browser_observe` 这样的名称。

## 智能体文件参考

| 字段                             | 默认值 | 用途                                                        |
| -------------------------------- | ------ | ----------------------------------------------------------- |
| `id`、`name`                     | 必填   | 唯一 `agent-` 前缀 ID 与显示名称                            |
| `model`                          | 必填   | 已保存的模型 ID                                             |
| `instructions`                   | `""`   | 智能体角色提示词                                            |
| `capabilities`                   | `[]`   | 启用的能力列表（`dynamic_environment`、`web`、`skills` 等） |
| `tools`                          | `null` | 可选的精确工具名白名单                                      |
| `subagents`                      | `[]`   | `markdown:` 或 `agent:` 子条目列表                          |
| `mcp_servers`、`harness_plugins` | `null` | 选用的 MCP 服务器 ID（`null` 继承默认）与插件 ID 列表       |
| `tool_search`                    | `null` | 可选的分组工具按需发现计划                                  |
