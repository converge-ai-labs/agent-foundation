---
title: 内置平台工具权限与边界参考
description: 了解 Service Agent 如何在调用方委托权限下安全执行平台管理工具，以及配置差量更新与外部治理边界。
---

配置 [Agent Composer](agent-composer.md) 或自定义平台工具时使用本页。外部客户端请使用[管理 MCP](mcp.md)。

## 内部 agent 工具

Service 管理的 agent 使用独立的内部平台工具目录。Host 将 Run 凭证提供给 `/api/v1/platform-tools/`；外部工作空间密钥使用下文介绍的管理连接。内部工具接收直接的任务字段和带版本条件的差量，返回业务结果，不会回退到原始 API 工具。例如，修改 agent 的模型只提交 `agent_id`、原读取状态的 `expected_version` 和 `model`，其余配置由 Service 保留。Schedule 工具根据任务指令和执行选项构造 invocation。连接秘密仍通过受控配置或授权流程处理。内部 Run 凭证不能使用外部管理 MCP 或原始产品 HTTP 绕过工具准入。

旧版保存的 agent 请在升级前完成[平台工具切换](upgrade-notes.md#internal-platform-tools)。

修改 Agent 配置时，指定 `base_revision_id` 就必须显式指定 `make_default`，否则返回 `invalid_argument`。缺少必填版本会导致参数校验失败，版本过期则返回 `precondition_failed`。遇到冲突应重新读取并审核新的变更，不能悄悄替换已获批准的版本。

外部客户端使用[管理 MCP](mcp.md)，其参数包括 HTTP 响应封装和 `request_body`。

## 用量、Webhook 与环境凭据

`usage` 工具集提供九个现有查询操作，需要工作空间读权限；成员归属查询另需管理员权限。`subscriptions` 提供三个读取操作和三个需要审核的非敏感写操作，全部受 Run 接受时的管理员权限限制。`egress_credentials` 只提供四个元数据或应用状态查询。普通 Agent 按需启用这些工具集，当前 Composer 定义默认启用。

Composer 的原生客户端工具 `configure_webhook` 和 `configure_egress_credential` 会暂停 Run，等待 Console 私密表单。当前用户通过现有 HTTP 接口执行修改，密钥和令牌不进入工具参数或结果。凭据写操作仍不向内部或外部 MCP 开放。使用流程、版本冲突和异步应用规则见 [Composer](agent-composer.md#configure-webhooks-and-credentials)。

## 管理独立会话

启用 `execution_control` 后可使用 `create_thread`、`send_thread_message` 和 `interrupt_run`。该工具集默认关闭，Composer 也不启用，写操作默认需要审核。同时启用 `execution` 可查询进度与结果，选择 `platform-operations` 内置 skill 可提供操作指导。调用需要当前工作空间的 `run` 权限，并受调用方 run 接受时的权限限制。

```json
{
  "toolsets": {
    "execution": { "enabled": true },
    "execution_control": { "enabled": true }
  },
  "builtin_skills": ["platform-operations"]
}
```

通过 `create_thread(agent_id="agent_...", message="Investigate the failed deployment", idempotency_key="investigation-1")` 创建任务。可用 `agent_revision_id` 选择具体版本。不传 `session_id` 时创建新 session，可指定 `title` 和 `labels`；传入 `session_id` 时，在已有 session 下创建 thread。选择已有 session 时不能同时传入新 session 的元数据。可选的 `environments` 沿用普通初始挂载参数；省略时使用所选 agent 的默认环境设置。

回执返回 `session_id`、`thread_id`、`entry_id`、`entry_status`、`run_id` 和 `run_status`，表示已提交。run ID 为空时，消息仍在排队。通过 `get_inbox_entry` 查询消息分配情况，用 `get_thread` 查询当前和最近 run ID，再用 `get_run` 和 `list_run_items` 跟进执行。输出正文通过 `read_content` 引用读取。

| 工具                  | 行为                                                                                                                   |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `create_thread`       | 创建独立 thread 并提交第一条文本消息。                                                                                 |
| `send_thread_message` | 接收 `thread_id`、agent/版本、文本和幂等键。`delivery="steer"` 可以加入兼容的运行中 run；`next_run` 排队等待后续执行。 |
| `interrupt_run`       | 接收 `run_id`。立即取消尚未开始执行的 run，或请求运行中的 run 在安全边界停止。通过查询 run 确认取消完成。              |

创建或发消息后结果不确定时，保留原幂等键和全部参数进行重试。同一键对应不同请求会返回 `idempotency_key_reused`。完全相同的重试返回同一条消息及其当前分配和状态，仍需通过当前权限检查。中断可以重复调用；已完成、失败或等待中的 run 会返回冲突。

独立 thread 没有 subagent 父子关系或自动结果回传，不复制调用方历史、MCP headers 或 bot 身份。需要父子任务委托时使用已配置的 subagent。发送消息不会解除 run 的等待状态；取消 run 后，队列不会自动推进，直到显式操作继续 thread。中断不会归档 thread，也不设置 bot 专用的持续暂停状态。bot 专用的会话映射和暂停控制仍由 bot 管理。

## 连接已有环境

启用 `environments` 工具集后，agent 可以使用 `list_connectable_environments` 和 `connect_environment`。工具沿用当前 Run 的委托权限，不暴露凭证。查询返回可使用的已有环境及其配置能力，不会启动环境或验证就绪状态。

使用环境 ID 和新别名连接，例如 `connect_environment(environment_id="env_...", alias="dev")`，即可给当前 Run 添加命名挂载。如需同时供后续普通 Run 使用，设置 `persist_to_thread=true`，并传入通过 `get_thread` 读到的 Thread `expected_version`。版本过期或别名冲突时，两处写入都不会发生。已有挂载和默认环境保持不变。

新别名只会在当前工具批次结束后的下一次根模型请求中生效。同一批次内不能使用新别名，即使通过编排工具串行调用也不行。下一次模型响应应先确认当前环境上下文中出现该别名，再调用 Shell、Files 或 Computer 工具。不需要用户额外发一条消息。接受挂载不代表远端已经就绪，首次使用仍可能触发准备或返回环境不可用。Agent 工具设置和环境权限继续生效。

通过 `get_thread.environment_mounts` 查询 thread 的默认挂载，结果与同次返回的 thread `version` 一致。通过 `get_run` 返回的 `content.environment_mounts` 引用调用 `read_content`，可查询 run 已接受的挂载；仅添加到 run 的挂载不会出现在 thread 默认设置中。这两种查询都不是实时连接检查。恢复会保留已接受的新增挂载；已开始的后台操作继续使用原有环境范围。

启用此工具集前，应升级全部 Control 和 Worker，并执行数据库保护规则迁移。旧 Worker 即使能读取挂载记录，也无法应用运行中的新增挂载。
