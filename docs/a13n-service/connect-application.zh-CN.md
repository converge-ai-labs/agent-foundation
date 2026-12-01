---
title: 接入业务应用
description: 使用工作区 API 密钥、官方多语言 SDK 或带幂等键与审批恢复机制的 HTTP API 将托管 Service 智能体集成到后端服务。
---

准备 **Service URL**、**Agent ID** 与工作区 **API 密钥**（需具备 `runner` 及以上权限；生产应用建议使用独立[服务账号](identity.md#service-accounts)，并将密钥保留在服务端），即可将后端服务接入已在 Console 验证通过的智能体。

## 配置凭据

在 Console 打开目标智能体的菜单，点击 **Connect to app**。将 `A13N_SERVICE_URL` 设为部署的基础 URL，将 `A13N_AGENT` 设为智能体 ID。创建或选用工作区 API 密钥，通过环境变量 `A13N_API_KEY` 提供给后端。

接入实时语音请使用[实时会话 API（Alpha）](realtime.md)。后端使用工作区 API 密钥换取一次性票据，再将票据交给客户端。

## 使用官方 SDK 快速接入

将示例保存为 `call_agent.py`，执行 `uv run --python 3.13 --with 'a13n==0.8.0' call_agent.py`。TypeScript、Go 和 Rust 示例见 [SDK 快速入门](sdks.md#choose-a-client)。

```python title="call_agent.py"
import asyncio
import os
from a13n import Client

async def main():
    async with Client() as client:
        run = await client.agents(os.environ["A13N_AGENT"]).run("Name two colors.")
        print(run.output if run.status == "completed" else run.status)

asyncio.run(main())
```

保存 `run.thread_id`，以便在 Console 的 **Sessions** 中找到这段对话。再次调用 `agent.run(...)` 时传入 `thread=run.thread_id`，即可在同一线程继续对话。

## 处理等待中的结果

当 `run.status == "waiting"` 时，使用 Python 的 `run.pending_approvals` 和 `run.pending_calls` 查看待处理请求。收集用户决定或客户端工具的执行结果，按 `tool_call_id` 整理成完整的 `answers` 映射，调用 `await client.runs(run.id).resume(answers)`。在返回的句柄上执行 `await successor.result()`，等待后续运行的结果。

直接使用 HTTP 时，携带新的 `Idempotency-Key`，将 `approvals` 和 `calls` 两个映射提交到[恢复运行的端点](agents-and-runs.md#resume-a-waiting-run)。

## 直接通过 HTTP 集成

设置上述环境变量后，使用 `curl`、`jq` 和 `uuidgen` 提交消息。如果因未收到响应而重试，请复用原来的 `Idempotency-Key` 和请求体。

```sh
MESSAGE_KEY=$(uuidgen)

curl --fail-with-body -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$A13N_AGENT\",\"payload\":{\"content\":[{\"type\":\"text\",\"text\":\"Name two colors.\"}]}}" \
  > submitted.json

THREAD_ID=$(jq -r '.thread.id' submitted.json)
SESSION_ID=$(jq -r '.thread.session_id' submitted.json)
ENTRY_ID=$(jq -r '.entry.id' submitted.json)
```

轮询收件箱条目，直到状态变为 `consumed`。如果状态变为 `failed` 或 `withdrawn`，停止轮询并查看条目详情。

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, assigned_run_id}'
```

条目进入 `consumed` 状态后，将 `RUN_ID` 设为该条目的 `assigned_run_id`。当运行状态为 `accepted` 或 `running` 时，继续轮询：

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, output, pending, failure}'
```

如需继续对话，使用新的 `Idempotency-Key` 向 `POST /api/v1/threads/$THREAD_ID/inbox` 提交消息。如需接收实时输出事件，可订阅[会话 SSE 流](stream-and-read-results.md#follow-a-session-stream)（`$SESSION_ID`）或 [Webhook](webhooks.md)。

可以使用内置的 [Connector 事件](connector-events.md)接收 Composio 账号事件，并直接启动 Agent 对话。
