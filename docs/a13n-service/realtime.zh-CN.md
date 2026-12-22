---
title: 实时会话 API（Alpha）
description: 通过 WebRTC 或 WebSocket PCM，在 Service 中接入 OpenAI、Azure OpenAI、Gemini Live 或 xAI 的原生语音会话。
---

Service 实时会话让客户端连接到使用原生实时模型的 Agent。语音和文本共用同一段会话，并可使用 Agent 的工具和对话历史。接口处于 **Alpha** 阶段；客户端应兼容新增字段和事件类型。

## 开始会话

为 Agent 选择使用实时调用 API 的[模型](models.md)作为主模型。在应用后端使用具备 `run` 权限的[工作区 API 密钥](connect-application.md)，先查询能力，再申请一次性票据：

```bash
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime?agent_id=$AGENT_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"

curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime/sessions" \
  -H "Authorization: Bearer $A13N_API_KEY" -H 'Content-Type: application/json' \
  -d "{\"agent_id\":\"$AGENT_ID\",\"transport\":\"websocket\"}"
```

申请前检查 `can_start` 和 `transports`。查询结果也会返回 PCM 采样率、配置的会话时长上限，以及模型是否支持手动打断。通过 `accepts_images`、`supported_image_types` 和 `max_images_per_input` 查看所选模型是否支持图片附件、支持的图片格式及每条输入的图片数量上限。

后端只把票据响应交给音频客户端。客户端应在 `expires_in`（30 秒）内连接 Service 同源的 `websocket_path`，按顺序将协议名和票据作为 WebSocket 子协议传入：

```js
const endpoint = new URL(ticket.websocket_path, serviceOrigin);
endpoint.protocol = endpoint.protocol === "https:" ? "wss:" : "ws:";
const socket = new WebSocket(endpoint, [ticket.subprotocol, ticket.ticket]);
socket.binaryType = "arraybuffer";
socket.onmessage = ({ data }) => {
  if (typeof data !== "string") return; // 按 audio_output_hz 播放 PCM。
  const event = JSON.parse(data);
  if (event.type === "ready") {
    socket.send(JSON.stringify({ type: "text", text: "你能做什么？" }));
  }
};
```

票据返回 `session_id`、`thread_id` 和 `run_id`。连接后的 `accepted` 帧确认运行已创建。收到 `ready` 后再发送文本或媒体，无需另发启动帧。发送 `{"type":"stop"}` 挂断，并立即停止本地媒体；`sealed` 确认运行最终状态。若连接先关闭，请通过 `GET /api/v1/runs/{run_id}` 查询运行，再决定是否重连。

## 接续会话或创建分支

申请票据时使用 `agent_id`，按目标选择会话位置：

| 目标               | 票据请求字段                                                                                                                               |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------ |
| 开始新会话         | 省略 `thread_id` 和 `fork_run_id`。可用 `draft` 发送开场文本，用 `memory` 配置会话记忆，用 `memories` 和 `environments` 指定初始线程挂载。 |
| 接续原对话         | 传入现有 `thread_id`，在线程仍开放且空闲时接续已保存历史。查询可用性时也传入同一个 ID。                                                    |
| 从某次通话创建分支 | 传入已封存的实时运行的 `fork_run_id` 和原 agent 的 `agent_id`。分支在原会话内新建线程，继承该运行的历史、agent 修订和运行选项。            |

同一个空闲线程可以交替运行普通文本和实时会话。发起通话时，选择使用实时模型的 agent 修订，或在票据请求中通过 `options.overrides.model` 指定实时模型的 key；用后一种方式时，可用性查询传入同一个 `model`。切回[普通文本运行](agents-and-runs.md#submit-a-message)时，选择非实时模型。保持 WebSocket 传输并设置 `audio: false`，即可在通话中仅发送文本或受支持的图片，同时仍接收语音回复；WebRTC 需要音频输入。

## 在语音通话中添加图片

开始通话前或通话中都可以添加图片。可以附带文字，也可以只发送图片。所选模型支持图片时，Console 会显示附件按钮：

- OpenAI Realtime 和 Azure OpenAI Realtime：每条消息最多四张 JPEG 或 PNG 图片。
- Gemini Live：每条消息可添加一张 JPEG 图片，因为文字回合只能带上最近的一帧。
- NexusHub Live — 每条消息可发送一帧 JPEG 画面。
- OpenAI GPT-Live 和 Grok Voice：不支持附件。GPT-Live 适配器无法把文字问题和图片一起发送给视觉后端。

单张图片最大 4 MiB，同时受当前部署的上传限制约束。

API 客户端可从 `GET /api/v1/realtime` 读取 `accepts_images`、`supported_image_types` 和 `max_images_per_input`。先通过 `POST /api/v1/uploads` 上传文件，再用 `POST /api/v1/assets` 创建资源。若要在开场消息中添加图片，把资源 ID 放入票据请求的 `draft_asset_ids`。通话中可通过 WebSocket 发送 `{"type":"input","text":"你看到了什么？","asset_ids":["ast_…"],"respond":true}`；只发图片时可省略 `text`。`respond` 默认为 `true`；设为 `false` 可添加输入而不立即请求回复。文本字段上限为 8,192 个字符。收到带 `recoverable: true` 的 `invalid_argument` 时，本条输入未送达，可以修改后重发，无需重连。

## 选择提供方和传输方式

| 模型 API          | 提供方                | 语音传输方式          | PCM 输入 / 输出 | Service 验证方式               |
| ----------------- | --------------------- | --------------------- | --------------- | ------------------------------ |
| `openai.realtime` | OpenAI Realtime       | WebRTC、WebSocket PCM | 24 / 24 kHz     | 上游适配器与确定性测试         |
| `openai.live`     | OpenAI GPT-Live       | WebRTC、WebSocket PCM | 24 / 24 kHz     | 上游适配器与确定性测试         |
| `nexushub.live`   | NexusHub GPT-Live 1.2 | WebSocket PCM         | 24 / 24 kHz     | 本地 WebRTC 回环测试和模拟网关 |
| `azure.realtime`  | Azure OpenAI Realtime | WebRTC、WebSocket PCM | 24 / 24 kHz     | 上游适配器与确定性测试         |
| `google.realtime` | Google Gemini Live    | WebSocket PCM         | 16 / 24 kHz     | 上游适配器与确定性测试         |
| `xai.realtime`    | xAI Grok Voice        | WebSocket PCM         | 24 / 24 kHz     | 上游适配器与确定性测试         |

表中的验证使用模拟传输和适配器，未发起真实的提供方调用。部署前请用自己的凭据验证计划使用的模型和传输方式。

- **WebSocket PCM：** 使用二进制帧收发单声道、16 位有符号小端 PCM。每个输入帧须包含完整采样，大小不超过 16 KiB。按 `ready.audio_input_hz` 对采集音频重采样，按 `ready.audio_output_hz` 播放。兼容旧客户端的 `ready.audio_hz` 始终表示输出采样率。根据 `ready.supports_interruption` 决定是否提供手动打断。
- **WebRTC：** 创建仅含音频的 `RTCPeerConnection`。票据中的 `ice_servers` 可提供 STUN 或 TURN 配置，构造浏览器配置时省略空的用户名和凭据。以 `{"type":"offer","sdp":"…"}` 发送本地 SDP（WebSocket 接受连接后 10 秒内，最多 32,768 个字符），再应用 `answer.sdp`。收到 `ready` 且媒体连接就绪后再开始音频收发。WebRTC 的媒体格式由浏览器协商，无需按 Service 返回的 PCM 采样率重采样。

以下端点限制适用于直连模式。NexusHub Live 需由运维人员单独配置。 提供方凭据保留在 Service。请使用官方端点：`api.openai.com`、`api.x.ai`、`generativelanguage.googleapis.com`，或 `*.openai.azure.com` 下的 Azure OpenAI `resource_endpoint`。实时连接使用提供方 API 密钥（OpenAI 使用默认的 Bearer 认证），不支持自定义网关、附加请求头或会话亲和请求头。Azure 通过 `resource_endpoint` 配置资源地址，Gemini 使用默认端点；两者均须留空 `base_url`。

### NexusHub Live

NexusHub 必须支持 `POST /v1/live/tasks`（`gpt-live.v1`）和 `POST /v1/chat/completions`，同一枚令牌须有权调用这两个接口。在 Control 和 Worker 上设置 `providers.nexushub_live_base_url = "https://gateway.example.com/v1"`，把示例域名替换成实际网关域名。留空即禁用。允许 Worker 访问 HTTPS 网关和票据指定的 WSS 信令服务，并通过 UDP 连接上游 WebRTC 对端。

在 **模型 → 添加模型** 中选择类型为 `openai` 的兼容提供方，基础 URL 必须与上述配置完全一致。选择 Bearer 认证，在 API Key 字段填写 NexusHub 令牌，不要设置额外请求头或会话亲和性。选择 **NexusHub GPT-Live 1.2**（`nexushub.live`）。模型名依次填写 Live 能力键、`+` 和支持视觉及函数调用的 Chat Completions 模型，例如 `live-ability+vision-planner`。为 agent 选择保存的模型。申请票据前检查 `can_start` 和通话时限。单次通话上限为 270 秒，部署配置的上限更短时以该配置为准。

使用 WebSocket PCM 同时录音和播放。共享屏幕时，连续发送 `{"type":"input","asset_ids":["ast_…"],"respond":false}` 消息，每条引用一个已有的 JPEG 资源。Worker 通过只发送的 WebRTC 视频轨传输最新画面。逐帧上传会增加存储用量和延迟。连接 Computer 桌面后，Worker 可以直接发送画面，无需触发回复。客户端与 Service 之间不协商原始视频轨。

GPT-Live 用 ID 标识委派任务。Worker 将最近的转写、最新的 JPEG（如有）、agent 指令和可用工具定义发送给同一网关的第二个模型。该模型每次可提议调用一个工具。agent 校验参数、处理审批并执行工具，将文本结果送回语音会话。两个模型都可能计费。请确认数据策略允许与二者共享屏幕和对话。

## 处理字幕、审批与打断

- **字幕：** 收到 `transcript` 时，按 `message_id` 和 `role`（`user` 或 `assistant`）更新字幕。用 `text` 替换当前文本；`final: true` 表示本次转写结束。通话后，通过[已保存的展示项](stream-and-read-results.md#results)读取会话记录。
- **工具审批：** 收到 `approval_required` 时，展示工具 `name` 和 `arguments`（字符串），然后发送 `{"type":"approval","call_id":"…","approve":true}` 或 `approve: false`。提交决定或收到相同 `call_id` 的 `approval_expired` 后移除提示。连接结束时清除所有提示；工具实际是否执行，以保存的结果为准。
- **PCM 打断：** 从零开始累计每个输出二进制帧的字节偏移，把客户端丢弃的帧也计算在内。出现输出缺口后，`playback_position.offset` 指定下一帧的起始偏移。打断时立即停止播放，清空待播放队列，发送 `{"type":"interrupt","played_bytes":6000}`（例如，设备已播放从 4,800 开始的帧中的 1,200 字节）。等 `interrupted` 到达后再接收新的播放数据。支持截断的模型使用这个位置对齐已播放的内容。
- **WebRTC 打断：** 将本地播放静音，发送 `{"type":"interrupt"}`。在新语音触发 `playback_start` 时解除静音；若提供方继续生成被打断的回复（例如 GPT-Live），等到 `playback_end` 再解除静音。`interrupted` 表示 Service 已处理打断。客户端可以响应服务端的 `barge_in`（检测到用户开口或提供方报告打断），并根据 `ready.supports_interruption` 决定是否显示手动打断按钮。

## 处理限额和失败

票据中的 `max_duration_seconds` 是实际生效的时长上限。省略请求字段可使用服务器上限，默认为 30 分钟；也可以在 30 秒和服务器上限之间指定时长。时长从提供方连接就绪时开始计算。上限超过 60 秒时，Service 会在到期前一分钟发送一次 `limit_warning`（`remaining_seconds: 60`）。会话默认在 5 分钟内无对话活动时结束；语音、文本、工具执行和审批决定均算作活动。前台工具执行或等待审批期间暂停空闲检查。运维人员可将 `worker.realtime_idle_seconds` 设为 `0` 关闭空闲超时。适用时，可使用 `options.max_usage.requests` 限制模型请求次数。

收到 `ending` 后停止采集和播放，等待 Service 保存 Run。按 `sealed.status`、`sealed.reason`（如有）或错误帧中的 `code` 处理结果。滚动升级时也留意带有 `code: "worker_draining"` 的 `draining` 帧：

| 错误码或原因                                   | 客户端处理方式                                                           |
| ---------------------------------------------- | ------------------------------------------------------------------------ |
| `duration_limit`、`idle_timeout`               | 运行以 `completed` 结束。如用户希望继续，可在同一线程发起新会话。        |
| `usage_limit_exceeded`、`authority_revoked`    | 等待预算或访问权限调整后再试。                                           |
| `invalid_argument`                             | 修正请求或帧。若错误帧含 `recoverable: true`，可以在同一连接内修正输入。 |
| `realtime_transport_failed`、`worker_draining` | 检查 Run 和 Thread，退避后申请新票据。                                   |
| `realtime_unavailable`                         | 重新查询可用性，并检查 Service 或提供方是否就绪。                        |
