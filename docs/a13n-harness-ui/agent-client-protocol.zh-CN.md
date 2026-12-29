---
title: 通过 ACP 将客户端连接到 Harness UI
description: 在 Zed 或 JetBrains 中使用 Harness UI 的 ACP v1 Agent，或从其他程序通过 stdio 以无人值守模式启动。
---

`a13n-harness-ui acp` 在 macOS、Linux 和 Windows 上通过标准输入与标准输出提供 [Agent Client Protocol（ACP）](https://agentclientprotocol.com/) v1 服务，底层复用本地 Harness UI 配置与 SQLite 持久化 Thread，诊断日志输出至标准错误。

## 连接编辑器

在 macOS 或 Linux 上运行 `command -v a13n-harness-ui`，或在 Windows PowerShell 中运行 `(Get-Command a13n-harness-ui).Source`，查找可执行文件的绝对路径。使用绝对路径后，编辑器即使使用不同的 `PATH` 也能启动 Agent。

在 Zed 的设置中添加自定义 Agent：

```json
{
  "agent_servers": {
    "Harness UI": {
      "type": "custom",
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

在 JetBrains AI Assistant 中添加自定义 ACP Agent（通过 `~/.jetbrains/acp.json` 配置）：

```json
{
  "agent_servers": {
    "Harness UI": {
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

在客户端中选择 **Harness UI**。如果客户端提供 **Set up Harness UI**，选择它，在终端中连接 Model、配置 Agent，然后重试会话。你也可以自行运行 `a13n-harness-ui acp --setup`，或参照 [Harness UI 设置指南](setup.md)完成设置。设置完成后，发送一条简短提示验证连接。在交互模式下，Harness UI 会将工具审批请求转发给编辑器，提供单次生效的 **Allow once**（仅允许本次）和 **Reject once**（仅拒绝本次）选项，不修改已保存的权限规则。

如需指定其他配置文件，请将全局参数写在 `acp` 子命令之前：

```json
"args": ["--config", "/absolute/path/to/a13n-harness-ui.yaml", "acp"]
```

`acp` 和 `acp --setup` 都接受全局参数 `--config`、`--data-root` 和 `--no-update-check`。让编辑器和设置命令使用同一套配置路径与数据目录。在 `acp` 前传入 `--agent`、`--environment-mode` 或 `--environment-profile`，可以指定新建会话的默认值；重新打开会话时仍使用已保存的 Agent。请通过 ACP 选择 Thread，启动命令不接受 `--thread` 或 `--resume`。

## 由其他程序启动

通过管道启动 `a13n-harness-ui acp --unattended`，让 ACP v1 客户端经由标准输入与标准输出通信，并从标准错误读取诊断信息：

1. 调用 `initialize`。
2. 传入工作区绝对路径 `cwd` 调用 `session/new`，或传入已保存的会话 ID 及其首个本地根目录调用 `session/resume`（恢复失败直接返回错误，不会新建会话）。
3. 发送 `session/prompt`，在等待响应期间监听 `session/update` 实时更新，并通过 `session/cancel` 中止当前轮次。待收到终止响应后再确认最终答案。

用 `auth/status` 检查本地凭据，或用 `session/options` 预览 Agent、Environment 和 Model 选项；预览不会启动外部 Agent。在 `configOptions` 中先选 `agent` 和所需的 `environment`，再设置 Model。你可以选择任意已配置的 Agent；外部 ACP Agent 必须使用 Full Control，并自行登录。会话空闲时，可通过 `session/set_config_option` 保存选项变更。

调用 `session/new`、`session/load`、`session/resume` 或 `session/fork` 时，在 `cwd` 之外用 `additionalDirectories` 列出全部附加目录；省略时只使用 `cwd`。在 `systemPrompt` 中指定 `mode: "append"` 来追加文本指令。重新打开会话时，请重新提交此次连接使用的附加目录、指令和 MCP 服务。提示支持图片、音频、嵌入资源和资源链接；Harness UI 不会主动获取链接内容。

在纯本地的 Full Control 会话中，编辑器可以收到工作目录内的文件位置和差异。会话同时挂载远程设备时，Harness UI 会省略这些跳转信息，避免编辑器打开本地同名文件。

用 `session/status` 查看会话是已打开（`open`）还是仅保存在本地（`saved`）。`session/load` 会回放文本和工具调用，`session/resume` 跳过回放。`session/fork` 在同一 `cwd` 下打开独立副本，`session/set_title` 可修改标题。`session/close` 停止当前轮次并保留 Thread。`session/archive` 还会将它从默认列表中隐藏。用 `session/list` 的 `archived: "only"` 查找已归档会话，再调用 `session/unarchive` 恢复。`session/delete` 会永久删除 Thread。

无人值守模式会隐藏需要外部输入的工具及生效权限为 `ask` 或 `deny` 的工具，也会拒绝外部 ACP Agent 发来的权限申请和询问。非交互式 MCP 工具和 Shell 继续遵循常规权限；需要人工审批的 Shell 调用会失败。可在交互式 ACP 会话、TUI 或 WebUI 中处理已保存的待办决定。只需执行一条无头提示时，请使用始终以无人值守模式运行的 [`a13n-harness-ui run`](command-reference.md#run)。

## 使用 a13n 扩展

标准 ACP 客户端可显示工具进度、可映射到本地工作区的文件差异、会话标题、可用命令和已观测的用量。支持 ACP 通知、上下文压缩和子代理的客户端可以在 `initialize` 中声明相应能力。

### 检查当前会话

在交互式 ACP 会话中输入 `/status`、`/context`、`/usage`、`/tools`、`/work`、`/subagents`、`/executions` 或 `/config`。这些命令读取当前 Thread，不调用模型，也不写入对话历史。`/usage root` 只查看根 Agent 的用量，`/usage subagents` 查看子代理用量。无人值守会话需要显式启用斜杠命令。

程序可通过 `_a13n/inspect` 查询已建立会话的 `sessionId`。例如，传入 `sections: ["context", "usage", "inventory"]`，即可读取当前上下文占用、Thread 累计观测用量和资源清单。该请求也支持 `transcript`、`savedOutput` 和 `childOutput`；翻页或按需读取时，使用服务端返回的游标和输出引用。模型运行期间也可以查询。

### 协商结构化更新

`initialize` 响应会声明 `dev.a13n.harness-ui`（`version: 2`）及其功能。标准 ACP 仍使用 `protocolVersion: 1`。支持该扩展的客户端可在 `initialize` 中传入以下 `clientCapabilities`：

```json
{
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "events": true,
      "contextBreakdown": true,
      "slashCommands": true
    }
  }
}
```

请求可以省略 `version`；如果提供，值必须为 `2`。`events` 启用 `_a13n/event`、详细用量报告和引用更新。引用更新通过空的 `agent_message_chunk` 发送，使用原文的标准 `messageId`。`contextBreakdown` 补充按文本字符计量的上下文明细；`slashCommands` 可为无人值守会话开启本地命令。未启用这些选项时，客户端仍可接收标准 ACP 更新并调用 `_a13n/inspect`。

`usage_update` 提供当前上下文窗口和已知累计美元费用。提示响应的 `usage` 统计本轮用量；扩展元数据中的 Thread 用量区分根 Agent、子代理和未知费用记录。用量报告分块传送变动记录，展示累计用量时请读取 Thread 合计值。

需要追踪中途引导时，在提示的 `_meta` 扩展命名空间中为每轮提供新 `turnId`，并为每个内容块提供 `inputIds`。`_a13n/input_accepted` 表明输入已进入主模型请求；调用 `_a13n/steer` 时用 `sessionId`、`turnId`、`inputId` 和 `text` 指定正在运行的轮次。断线或返回 `delivery: "unknown"` 时，不要重发引导输入。提示成功后，如已提交最终回答，扩展元数据会通过 `finalMessage` 标明它的位置。

### 传入会话级 MCP 服务

每次打开会话时，在 `mcpServers` 中传入可信的 stdio、Streamable HTTP 或 SSE 服务。远程服务使用 HTTPS，本机回环地址也支持带认证头的 HTTP。服务在 Run 中按需启动。

**使用 `--unattended` 时，省略 `unattendedSafeMcpServers` 会允许启动客户端传入的全部服务。** 如需全部禁用，请显式传入 `[]`。如需限制范围，请按下例列出允许启动的服务名。工具权限仍然生效，无人值守时服务无法请求人工输入。可通过 `omittedMcpServers` 查看跳过的服务：

```json
{
  "cwd": "/absolute/path/to/workspace",
  "mcpServers": [
    { "name": "repo-tools", "command": "/absolute/path/to/mcp-server", "args": [], "env": [] }
  ],
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "unattendedSafeMcpServers": ["repo-tools"]
    }
  }
}
```

`_meta["dev.a13n.harness-ui"].omittedMcpServers`: `[{"name": "...", "reason": "unattended_safety_not_declared"}]`

如需管理 Project、Thread 与 Inbox，请单独使用 [WebUI 管理 MCP 端点](http-api.md#manage-projects-threads-and-inbox-over-mcp)。

> [!WARNING]
> ACP 进程运行在已配置的 Harness UI Environment 中，不受编辑器沙箱规则约束。请仅提供可信的 stdio MCP 命令，这些命令会直接在 ACP 宿主机上执行。
