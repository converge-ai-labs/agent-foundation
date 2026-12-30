---
title: MCP、Agent Skills 与 ACP：如何选择边界
description: MCP、Agent Skills 和 ACP 怎么选？以一次只读的 GitHub PR 审查为例，比较接入工具、复用审查规程和发起 Agent 会话这三件事。
date: '2026-12-28'
authors: [a13n team]
---

让 Agent 访问工具和数据，用 **MCP**；让它按可复用的操作规程办事，用 **Agent Skills**；让编辑器接入负责执行任务的 Agent，用 **ACP**。

- **MCP 和 Skills 怎么选？** Agent 读不到 PR，先查 GitHub 连接和权限。能读到代码差异，却总漏掉必查项，就把审查步骤写进 `SKILL.md`。Skill 本身不授予仓库访问权限。
- **MCP 和 ACP 怎么选？** 应用已经在运行模型循环，只缺一个 GitHub 工具，就接入 MCP 服务。如果编辑器要把审查交给另一个 Agent 运行时，并接收进度更新，就发起 ACP 会话。

一次审查也可以同时用到三者：编辑器通过 ACP 发送任务，Agent 读取审查 Skill，再通过只读的 GitHub MCP 工具获取代码差异。

## 选择合适的边界

| 边界                          | 定义                                                                      | 适用场景                                                                     |
| ----------------------------- | ------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| Model Context Protocol（MCP） | 外部工具和资源的接口。远程连接可使用 OAuth 或服务端支持的其他凭据。       | Agent 需要在 GitHub 等外部系统中读取数据或执行操作。                         |
| Agent Skills（`SKILL.md`）    | 可移植的操作规程，包含名称、描述和可按需阅读的正文。                      | 反复执行的任务需要明确步骤。用到时再加载细节，避免无关规程占用提示词上下文。 |
| Agent Client Protocol（ACP）  | 客户端与 Agent 之间的会话接口。Agent 一侧的运行时负责调用模型和选择工具。 | 编辑器或工作台需要通过 ACP 适配器接入 Codex、Claude Code 等现有运行时。      |

项目的 `AGENTS.md` 放的是仓库的常设规则：以哪些契约为准、改动放在哪里、用什么检查验证。Harness UI 从当前工作区根目录发现项目指导文件。PR 审查的具体步骤可以放进 `SKILL.md`，执行审查时再读入上下文。参见 [Harness UI 指令与指导](/docs/zh-CN/a13n-harness-ui/agents-and-subagents/#instructions-and-guidance)和 [Harness Skills](/docs/zh-CN/a13n-harness/skills/)。

## 组合一次只读 PR 审查

1. **确定仓库规则。** 用 `AGENTS.md` 指明工程契约与必做检查。把审查步骤写进 `SKILL.md`：核对仓库和 PR 编号，对照基线检查差异，并在报告中给出文件位置。
2. **限制 GitHub 权限。** 使用细粒度个人访问令牌连接 [GitHub 远程 MCP 服务（英文）](/integrations/github/)。将私有仓库访问限定在选中的仓库，并授予 `Pull requests: Read-only` 权限。令牌自带 `Metadata: Read-only` 权限，仍能以只读方式访问所有公开仓库。发现查询工具后，用一条已知 PR 验证返回的标题和 URL。在 a13n Service 中，可通过[连接](/docs/zh-CN/a13n-service/tools/)筛选工具，再为 Agent 分别配置工具权限。实际访问范围由凭据和工具策略决定。
3. **确定循环由谁运行。** 选择 Harness UI 原生 Agent 时，Harness 运行循环，可以暂停匹配触发规则的工具调用，等模型读完审查 Skill。选择[外部 ACP Agent](/docs/zh-CN/a13n-harness-ui/agents-and-subagents/#add-an-external-acp-agent) 时，由外部运行时执行审查，应当为该运行时配置指导文件、Skills 和 GitHub 访问。Harness 的触发规则用于 Harness Run。编辑器也可以从另一个方向接入：用 [`a13n-harness-ui acp`](/docs/zh-CN/a13n-harness-ui/agent-client-protocol/) 让 Harness UI 担任 ACP 会话的 Agent 端。

## 查看具体实现

[即时注入 Skill](/blog/zh-CN/just-in-time-skill-injection/)追踪了工具调用暂停后、模型读取 Skill 的过程。[生产 Agent 中的 MCP 与 ACP](/blog/zh-CN/mcp-and-acp-for-production-agents/)沿着工具发现、远程连接和外部 Agent 会话展开。[Harness MCP 文档](/docs/zh-CN/a13n-harness/mcp/)介绍了嵌入 Harness 的 Agent 如何建立连接。

[集成目录（英文）](/integrations/)列出了可用的远程连接，[编程 Agent 工作台（英文）](/use-cases/coding-agent-workbench/)说明如何在同一工作流程中使用仓库上下文、审批与验证证据。
