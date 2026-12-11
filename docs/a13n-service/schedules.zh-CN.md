---
title: 计划调度
description: 借助 Cron 定时表达式与一次性计划实现智能体自动化后台执行，提供防重入保护与独立审计流水。
---

\*\*Schedules（计划调度）\*\*让 Service 能够在指定的未来时间点或按照固定周期，自动向特定智能体下发提示词或结构化任务。无论是生成每日工程晨报、在深夜自动审计错误日志，还是定期为客户出具运营周报，计划调度都能在后台分布式计算节点上自主可靠运行。

## 创建和管理计划

在 Console 网页控制台中可以可视化创建并调试周期性计划：

1. 侧边栏进入 **Schedules → Create schedule**。
2. 填写计划名称（例如：`每日工程晨报生成`）。
3. 选择 **Recurring（周期性）**，输入标准的 5 段式 Cron 表达式（例如 `0 9 * * 1-5` 代表周一至周五的上午 09:00），并挑选对应的 IANA 时区（如 `Asia/Shanghai` 或 `America/New_York`）。
4. 点击 **Preview next times**，在保存前直观核对接下来 5 次触发的具体本地时间与 UTC 时间点。
5. 选择目标智能体，指定固定版本或始终跟随最新版本，并填写下发提示词（例如：*“汇总前一天的代码提交、合并的 PR 与关键报错，生成结构化的早会同步摘要。”*）。
6. 在 **Delivery target** 中，选择是**每次创建全新线程（New thread each time）**（适合独立单次报表）还是**复用同一会话线程（Reuse one thread）**（适合需要长期连贯记忆的历史日志）。
7. 保存计划。新建计划默认处于 `paused`（暂停）保护状态。
8. 点击 **Run once** 立即发起单次手动测试，查看输出与工具调用是否符合预期。
9. 确认无误后点击 **Enable**，正式激活全自动定时调度。

Service 会避免同一计划重复执行未完成的工作：如果前一次触发仍待提交或尚未执行结束，新到达的周期触发会被跳过，原因记为 `overlap`。

## 一次性计划

对于仅需在未来特定时刻执行一次的任务（例如在凌晨维护窗口自动执行数据库迁移脚本）：

1. 在创建弹窗中选择 **One time（单次）**。
2. 选择执行的具体日期与分钟级时间点。
3. 保存并启用该计划。
4. 到达设定时间后，Service 会自动派发任务，将计划状态置为 `completed`（已完成），并落盘审计结果。

临时提交故障可以在最大容忍延迟窗口（默认 300 秒）内重试。截止时间和最大尝试次数限制重试范围，不保证一定执行成功。

## 查看结果

计划的每一次触发，Service 均会生成一条独立的 **Occurrence（发生记录）** 用于全生命周期审计追踪：

| Occurrence 状态 | 含义                                       |
| :-------------- | :----------------------------------------- |
| `pending`       | 已保存触发意图，尚未完成提交               |
| `submitted`     | 消息已保存到 Inbox，可能仍在排队或正在执行 |
| `completed`     | 本次触发的 Run 已结束，请查看执行结果      |
| `failed`        | 提交被拒绝或尝试次数已耗尽                 |
| `skipped`       | 因工作重叠或超过截止时间而跳过             |
| `cancelled`     | 计划变更取消了尚未提交的触发               |

在计划历史列表中点击任意一条 Occurrence，即可展开查看生成的文本回复、具体的工具入参，或进入 Debug 视图复盘全链路追踪。

## 提交失败

临时提交故障会退避重试并遵守 `Retry-After`，直到本次触发的截止时间或最大尝试次数。超过截止时间记为 `skipped`，重试耗尽记为 `failed`。持续影响后续触发的权限或目标问题可能自动暂停计划。输入无效和未知内部异常只让本次触发失败，不会暂停后续触发。请在触发历史中查看 `reason` 和 `last_error`。

`submitted` 表示消息已交给 Inbox，也包括等待当前 Run 结束的排队消息。执行失败不会导致重新提交该消息。

## 使用 HTTP API

所有定时计划均支持通过 Service 标准 HTTP 接口完成创建、修改与手动下发。

调用 `POST /api/v1/schedules` 并携带幂等键：

```json title="create_schedule.json"
{
  "name": "每日工程晨报生成",
  "schedule": {
    "type": "cron",
    "expression": "0 9 * * 1-5",
    "timezone": "Asia/Shanghai"
  },
  "target": {
    "mode": "new_thread",
    "session_id": null
  },
  "invocation": {
    "agent_id": "agent_reporter_123",
    "agent_revision_id": null,
    "payload": {
      "content": [
        {
          "type": "text",
          "text": "自动生成今天上午的团队工程晨报。"
        }
      ]
    }
  }
}
```

接口返回生成的计划对象及其唯一 ID 和当前版本 ETag：

```json
{
  "id": "sched_abc123",
  "name": "每日工程晨报生成",
  "state": "paused",
  "created_at": "2026-11-20T10:00:00Z"
}
```

如需通过 API 立即触发一次手动测试运行：

```bash
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/schedules/sched_abc123/dispatch" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "If-Match: $SCHEDULE_ETAG" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{}'
```

常用管理接口：

| 操作行为             | HTTP 请求方式与路径                                      |
| :------------------- | :------------------------------------------------------- |
| **查询计划详情**     | `GET /api/v1/schedules/{id}`                             |
| **修改计划配置**     | `PATCH /api/v1/schedules/{id}`（需带 `If-Match`）        |
| **激活计划**         | `POST /api/v1/schedules/{id}/enable`                     |
| **暂停计划**         | `POST /api/v1/schedules/{id}/pause`                      |
| **归档计划**         | `POST /api/v1/schedules/{id}/archive`（需带 `If-Match`） |
| **分页查询触发历史** | `GET /api/v1/schedules/{id}/occurrences`                 |

### 在每次触发时复用环境和浏览器

让每次触发都使用相同的工作文件和浏览器登录状态，同时保留独立的对话历史。将 `target.mode` 设为 `new_thread`，再把下面两个字段合并到创建请求的 `invocation` 对象中。用同一工作空间内已有的资源 ID 替换示例值。可以只选其中一种资源。

```json
{
  "environments": [{"name": "workspace", "environment_id": "env_0123456789abcdef01234567"}],
  "browser_binding": {"browser_id": "browser_0123456789abcdef01234567"}
}
```

手动触发一次，打开该次触发的首个 Run，查看 `environment_mounts` 和 `browser_binding`。Service 在下发时检查资源 ID、状态和权限。若找不到资源、资源已释放或权限已撤销，请查看触发记录中的失败原因。

浏览器默认按 thread 隔离标签页：各 thread 共用浏览器配置和登录状态，各自管理自己的标签页。如果计划使用 `target.mode: "thread"` 复用同一对话，请直接在目标 thread 上绑定资源，并省略这两个初始字段。

## 订阅状态和加载历史

如需实时感知后台定时任务的推进过程，客户端可直接长连接监听对应会话流：

```text
GET /api/v1/sessions/{session_id}/stream
```

该 SSE 协议会在实时传输输出内容的同时，广播 `schedule` 与 `occurrence` 状态流。对于自动化告警与协同系统，建议在工作区配置 [Webhook](webhooks.md)，订阅 `schedule_occurrence.completed` 事件，即可在任务执行结束时将生成结果秒级推送至企业微信、飞书或 Slack 群组。
