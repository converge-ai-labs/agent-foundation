---
title: 配置参考
description: Harness UI 根配置文件 a13n-harness-ui.yaml、资源目录、优先级规则、内置工具、记忆以及 WebUI 服务器设置参考。
---

Harness UI 读取根配置文件 `a13n-harness-ui.yaml` 和同级资源目录：`models/`、`agents/`、`acp_agents/`、`projects/`、`devices/`、`extensions/`、`mcp/`、`subagents/`、`subscription_groups/` 和 `web_providers/`。

## 定位并校验配置文件

```console
a13n-harness-ui config path
a13n-harness-ui config validate
```

默认根配置路径为 `~/.a13n-harness-ui/a13n-harness-ui.yaml`。在任意子命令前传入 `--config /path/to/a13n-harness-ui.yaml` 可使用其他配置树。

`config path` 只解析路径，不读取 YAML。`config validate` 检查待用的配置文件及已安装的扩展。这两个命令都不会启动 App、导入登录凭据或改动数据目录。`config show` 和 `config subagents` 会启动 App，读取已接受的配置。

| 资源目录 / 文件              | 负责内容                                                                            |
| ---------------------------- | ----------------------------------------------------------------------------------- |
| `models/*.yaml`              | [提供方连接、凭据引用与请求参数](models-and-authentication.md#model-file-reference) |
| `agents/*.yaml`              | [指令、模型选择、能力与子智能体](agents-and-subagents.md#agent-file-reference)      |
| `web_providers/*.yaml`       | [可复用的宿主机搜索/抓取账号](native-and-web-tools.md#web-provider-accounts)        |
| `subscription_groups/*.yaml` | [有序订阅账号组](models-and-authentication.md#account-store-locations)              |
| `projects/*.yaml`            | [工作目录、设备绑定与默认值](environments-and-projects.md#project-file-reference)   |
| `devices/*.yaml`             | [远程 Envd 设备连接](environments-and-projects.md#add-device-bindings)              |
| `mcp/*.yaml`                 | [MCP 服务器定义](mcp.md#mcp-field-reference)                                        |
| `subagents/*.md`             | [轻量级 Markdown 子智能体](agents-and-subagents.md#write-a-markdown-subagent)       |
| `AGENTS.md`                  | [全局智能体指令](agents-and-subagents.md#instructions-and-guidance)                 |

## 优先级与生效时机

新对话按以下顺序解析默认值：**显式 CLI/界面选择 → 项目默认值 → 智能体默认值 → 根文件 `defaults`**。正在进行的运行保持其已捕获配置，编辑仅对后续运行生效。

Harness UI 的 `run_configuration.private_network_access` 默认为 `allow_local`，原生聊天可以连接本地模型和工具。将根配置设为 `deny`，即可把直连限制在公网地址。Agent 的 YAML 资源可以在顶层设置 `private_network_access`。Thread 配置也可设置同名字段，优先级高于 Agent；将覆盖值设为 `null` 即可继承。更改对后续 Run 生效。

## 最小根配置

```yaml title="a13n-harness-ui.yaml"
schema_version: "1"
defaults:
  agent: agent-coder
  environment_profile: environment-native
```

## 内置工具与子智能体

```yaml title="a13n-harness-ui.yaml — tools, input, and subagents"
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  enable_codeact: true
  execution:
    mode: auto
    foreground_wait_seconds: 5
  interaction_timeout_seconds: 120
input:
  steering_mode: immediate # 或 queued
agent_creation:
  allowed_agents: null # 省略/null 表示允许全部智能体，[] 表示禁用，或列出智能体 ID
  default_agent: null
  allowed_models: [model-primary]
  default_model: model-primary
subagents:
  include: [explorer, code-reviewer, executor]
  max_concurrent: 8
  dynamic:
    enabled: true
```

- `tools.enable_ask_user_question` / `enable_codeact`：全局开关，同时约束自动启用与智能体显式声明。
- `tools.ask_user_question_mode`：默认 `async`，智能体可继续工作，你可以在 [WebUI](webui.md#pending-questions-approvals-and-external-results) 或[终端](everyday-use.md#approvals-and-questions)回答。选择 `sync` 会在提问时暂停运行。WebUI 中可打开 **设置 → 对话** 切换模式。
- `tools.execution`：默认 `mode: auto`。CodeAct、下游 MCP 等符合条件的 Host 工具等待五秒后转入后台，原生与 ACP 智能体均适用。设为 `mode: inline` 可继续等待这些工具；基于进程的 Shell 仍会在 `foreground_wait_seconds` 后转入后台。在 WebUI 中打开 **设置 → 智能体 → 策略与执行 → 工具执行** 即可修改。
- `input.steering_mode`：`immediate`（默认）立即中断模型生成或释放受支持的工具等待；`queued` 在下一个安全边界送达。
- `agent_creation`：统一控制智能体创建新对话、Worker 与子智能体时允许及默认使用的智能体和模型；旧版 `subagents.dynamic.{allowed_models, default_model}` 加载时会自动提升到 `agent_creation`（若与新字段冲突则报错），在 WebUI 保存时自动迁移。

模型、原生智能体和 ACP 智能体的 YAML 均支持可选的 `description`，最多 2048 个字符。用它说明资源适合哪些任务，具体执行指令写在智能体的 `instructions` 字段中。

## Shell 审查快捷开关

打开**设置 → 智能体 → 策略与执行 → 命令审查**，为根对话和子对话中的 `environment.shell_exec` 调用启用自动审查。也可在 `a13n-harness-ui.yaml` 中设置 `security.shell_review`：

```yaml title="a13n-harness-ui.yaml — security.shell_review"
security:
  shell_review:
    enable: true
    model: model-reviewer
    risk_threshold: extra_high
    on_flagged: approval_required
    on_error: allow
```

审批阈值与 Codex Guardian 关联见[配置 Shell 审查](configuration-recipes.md#configure-shell-review)。

## 上下文恢复

自动上下文恢复默认开启，在模型提供方上下文窗口溢出时独立于主动压缩进行恢复。

## 显示设置

在**设置 → 偏好设置**中调整 WebUI 外观和通知。终端显示默认值可在**设置 → 健康与更新 → 终端 CLI** 中调整，也可写入 `a13n-harness-ui.yaml` 的 `display`。

在 `a13n-harness-ui.yaml` 或**设置 → 对话 → 行为 → 高级**中配置实例级收件箱开关（`inbox.enabled` 和 `inbox.auto_mark_read`，默认为 `true`）。各开关的作用见[查看收件箱](webui.md#read-your-inbox)。

## 后续消息建议

打开**设置 → 对话 → 行为 → 高级**，开启**建议后续消息**。助手回复后，空白输入框里可能出现建议。按 Tab 填入，按 Esc 关闭；是否发送由你决定。

原生聊天使用上一次回复的模型和上下文。ACP 聊天需要选择 **ACP 后续消息模型**；Harness UI 会向所选模型发送一小段对话、线程和任务摘要，以及已启用记忆中的精选摘录。如果对话中没有用户输入的文字，模型还会收到一小段全局指导，用于选择回复语言。如需在协调器 Worker 的聊天中也显示建议，请开启**为协调器 Worker 建议后续消息**。这三项分别对应 `a13n-harness-ui.yaml` 的 `input_prediction.enabled`、`input_prediction.model` 和 `input_prediction.include_workers`。

## 聊天标题

打开**设置 → 对话 → 行为 → 高级**，可以选择生成标题的模型，或添加指令，例如“统一使用中文，不超过十个字”。这项设置对应 `a13n-harness-ui.yaml` 中的 `chat_title_instructions`，同时适用于新对话的自动命名和**重命名对话 → 生成标题**。关闭自动命名后，仍可手动生成标题。

生成请求会将全局 `AGENTS.md` 的最多 4,000 个字符发送给标题模型作参考。未设置自定义指令时，标题跟随消息使用的语言；只发送图片等无法判断语言的情况，才使用全局沟通语言偏好。

即使当前 Run 允许访问私有网络，生成聊天标题时也只从公网目标获取 URL 提示，并遵守 Run 的主机规则。

## 聊天保留期限

Harness UI 默认将闲置满 30 天且符合条件的对话归档，并在归档满 7 天后永久删除符合条件的对话。可在 **设置 → 对话 → 行为 → 聊天保留** 修改这两个期限，也可以在根 YAML 中设置 `thread_retention.archive_after_days` 和 `thread_retention.delete_after_archive_days`。每项设置均接受正整数天数或 `never`（关闭该步骤）。生效后的设置会用于下一次维护扫描。

已置顶或加星的对话、关联尚未处理的 **需要你处理** 收件箱条目的对话、具有有效直接分享或未发送草稿的对话、定时任务关联的对话，以及正在处理的对话均受保护。在 **已归档对话** 中可查看距离永久删除还有多久。恢复对话后，闲置时间会重新计算。

## 文件记忆

启用持久化全局与项目 Markdown 记忆（存放在 `memory/`）：

```yaml title="a13n-harness-ui.yaml — memory"
memory:
  enabled: true
  auto_organize:
    enabled: true
    model: model-primary
```

可在 WebUI 的 **记忆** 面板中查看记忆文件与自动整理记录。

## 媒体理解与语音输入

- `media_understanding`（`image`、`audio`、`video`）：当前模型不支持原生读取对应媒体时的回退模型 ID，见[媒体理解默认模型](models-and-authentication.md#media-understanding-defaults)。
- `dictation`：在 **设置 → 对话 → 声音** 配置 Codex 订阅或音频模型语音输入，见[语音输入](webui.md#voice-input)。

## 本地 envd 运行时

在 `a13n-harness-ui.yaml` 的 `envd:` 下配置托管或自定义 `a13n-envd` 可执行文件、本地计算机使用（`computer_use: true`）及资源监控采样间隔（`monitoring_interval_seconds: 60`，范围 10–60）。详见[管理本地 envd](environments-and-projects.md#manage-local-envd)。

## 宿主机浏览器

在 `a13n-harness-ui.yaml` 中设置 `browser.mode`，可在启动时准备主机浏览器（默认值 `auto`），或关闭主机浏览器（`disabled`）。使用本地后端时，可在 `browser.executable` 和 `browser.vnc_executable` 中指定绝对路径。保存后重启 Harness UI 生效。

项目文件中的 `defaults.browser_bindings` 指定项目对话可用的浏览器。填入 `host` 或已配置的设备 ID，每项只能出现一次，第一项是默认浏览器。例如，`browser_bindings: [device-studio, host]` 默认使用 `device-studio`。填入 `[]` 可关闭浏览器工具，也可以在对话的「环境」中单独选择。详见[主机浏览器和设备浏览器](host-browser.md)。

## WebUI 允许的来源

通过反向代理运行 WebUI 时，在**设置 → 健康与更新 → 系统与存储**中添加允许的来源，或修改 `a13n-harness-ui.yaml`。重启 Harness UI 后生效：

```yaml title="a13n-harness-ui.yaml — webui.allowed_origins"
webui:
  allowed_origins:
    - https://workbench.example.com
```

默认 `[]` 仅允许监听地址；`["*"]` 允许任意来源。详见[反向代理](running-webui.md#reverse-proxies-and-public-addresses)。

## WebUI Bot

在 `a13n-harness-ui.yaml` 的 `webui.bot:` 下配置常驻 Bot，详见 [Bot](bot.md)。

## MCP 宿主连接管理

在**设置 → 连接 → MCP 服务器 → 高级**中选择由主机管理的服务器，并按需指定各服务器的协议版本。对应的 `a13n-harness-ui.yaml` 配置项如下：

- `mcp.host_owned_servers`：跨运行保持客户端存活的 MCP 服务器 ID 列表。
- `mcp.protocol_overrides`：按服务器 ID 覆盖协议版本（`auto`、`legacy` 或 `2026-07-28`）。

## 对象存储

对象存储让工具在同一对话中复用媒体和大型输出。在**设置 → 健康与更新 → 系统与存储**中设置单个对象的大小上限，以及临时对象的保留时间、数量和总容量上限。也可在 `a13n-harness-ui.yaml` 中配置 `process.max_object_bytes` 和 `process.object_store`。重启 Harness UI 后生效。

## 子代理详情保留期

子智能体结束并进入空闲状态后，Harness UI 默认保留七天的详细历史和可恢复的检查点。到期后，仍可查看执行状态、失败信息和已保存的最终回答。如果还要继续这项工作，可以委派新的子智能体，并把之前的回答作为上下文。

在**设置 → 健康与更新 → 系统与存储**中调整子智能体详情保留期，或在 `a13n-harness-ui.yaml` 中填写正整数天数。设为 `"never"` 可永久保留。重启 Harness UI 后生效。

```yaml
process:
  subagent_detail_retention_days: "never"
```
