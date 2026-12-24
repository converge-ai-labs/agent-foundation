---
title: 模型与认证
description: 在 Harness UI 中配置 API 密钥与 OAuth 订阅（Codex、ChatGPT、Grok、GitHub Copilot），设置推理深度并管理上下文窗口。
---

**Model**（`models/*.yaml`）是可复用的提供方连接与请求参数配置；**Agent** 通过 ID 选择模型，并叠加指令与工具。凭据与 YAML 配置分开存储。

## 创建与管理模型

在 WebUI 的 **Settings → Models** 或通过 CLI 添加模型：

```console
a13n-harness-ui add model
```

1. 选择 API 提供方/协议，或选择订阅连接（ChatGPT、Codex、Grok、GitHub Copilot）。
2. 绑定凭据：选用已保存密钥、输入新密钥、引用环境变量，或选择订阅账号组。
3. 选择推荐模型或填写提供方模型 ID，确认默认参数（推理深度、速度档位、上下文预算）后保存。
4. 在对话中切换该模型（TUI 使用 `/model`，WebUI 在输入框底部切换），发送一条简短消息验证连通性。

在 WebUI 中打开模型并选择 **模型默认设置 → 上下文**，可配置 **上下文预算**（Harness 用于管理上下文的工作 token 预算）、**自动压缩阈值**（默认 90%）和 **上下文提醒阈值**（默认 65%）。清空任一阈值即可恢复默认值；已知上下文窗口大小时，编辑器会显示估算的 token 数。

TUI 常用命令：

| 命令                               | 效果                           |
| ---------------------------------- | ------------------------------ |
| `/agent` 或 `/agent agent-primary` | 切换完整智能体配置             |
| `/model` 或 `/model model-primary` | 覆盖当前模型并记住为本项目默认 |
| `/model default`                   | 清除模型覆盖与项目记忆         |
| `/thinking` / `/thinking default`  | 查看或重置下次运行的推理深度   |
| `/status`                          | 查看当前智能体、模型与用量     |

## Codex 模型示例

1. 执行 `a13n-harness-ui login codex` 完成登录。
2. 在根配置目录（通过 `a13n-harness-ui config path` 查看）下保存 `models/codex.yaml`：

```yaml title="models/codex.yaml"
schema_version: "1"
kind: model
id: model-codex
name: Codex
route: openai-codex:gpt-6.2-sol
authentication:
  kind: codex_subscription
settings:
  openai_reasoning_effort: high
  openai_reasoning_summary: detailed
  openai_store: false
model_characteristics:
  context_window_tokens: 350000
  proactive_context_management_threshold: 0.65
  compact_threshold: 0.90
```

3. 运行 `a13n-harness-ui config validate`，随后在对话中执行 `/model model-codex` 并发送测试消息。

Codex 订阅模型使用提供方的默认推理模式。Harness UI 隐藏**推理模式**选项，发送或重试时会忽略以前选择的 Pro 或 Standard。推理强度和速度仍可调整。支持该功能的 OpenAI Responses API 模型提供显式推理模式选项。

## 模型文件参考

每个模型文件均需包含 `schema_version: "1"`、`kind: model`、唯一的 `model-` 前缀 ID 以及 `name`：

| 字段                    | 默认值 | 用途                                                 |
| ----------------------- | ------ | ---------------------------------------------------- |
| `route`                 | 必填   | 提供方与模型 ID（如 `openai-responses:gpt-5`）       |
| `authentication`        | 必填   | 与路由匹配的凭据来源                                 |
| `settings`              | `{}`   | 请求参数（推理设置、`max_tokens`、`temperature` 等） |
| `model_configuration`   | `{}`   | 连接参数（`base_url`、`session_affinity_header`）    |
| `model_characteristics` | `null` | 本地上下文预算、压缩阈值与媒体输入策略               |

API 密钥认证二选一引用环境变量或已保存密钥（通过 `a13n-harness-ui auth key set key-primary` 保存）：

```yaml
authentication:
  kind: api_key
  env: OPENAI_API_KEY # 或 credential_ref: key-primary
```

订阅认证使用 `chatgpt_subscription`、`codex_subscription`、`grok_subscription` 或 `copilot_subscription`（Codex/Grok 可选填 `group`）。

### 上下文与模态策略

在 `model_characteristics` 中配置本地预算与多模态能力：

| 字段                                     | 默认值     | 含义                                                                                                          |
| ---------------------------------------- | ---------- | ------------------------------------------------------------------------------------------------------------- |
| `context_window_tokens`                  | `null`     | 本地工作上下文预算                                                                                            |
| `proactive_context_management_threshold` | `0.65`     | 工具结果返回后触发提醒的上下文比例；设为 `null` 可关闭此类提醒                                                |
| `compact_threshold`                      | `0.90`     | 触发上下文压缩的比例阈值                                                                                      |
| `capabilities`                           | `[]`       | 二进制输入声明：`image_understanding`、`audio_understanding`、`video_understanding`、`document_understanding` |
| `image_input`                            | 默认策略   | 图片限制（`max_images`、`image_retention_ratio`、`max_image_bytes`、`support_gif`）；`null` 表示禁用          |
| `video_input.max_video_bytes`            | `10485760` | 单个视频及单次请求的 Base64 编码体积上限                                                                      |
| `audio_input.max_audio_bytes`            | `10485760` | 单个音频文件及单次请求的 Base64 编码体积上限                                                                  |

## 原生请求参数与连接配置

打开 **设置 → 模型 → 提示词缓存**，可设置实例默认值，也可分别为 Anthropic 和 OpenAI 设置保留时长。选择 **跟随默认值** 可继承实例设置；选择 **关闭** 则不再为该提供方添加默认缓存设置。对应的 `a13n-harness-ui.yaml` 配置如下：

```yaml
auto_prompt_cache:
  anthropic: 5m
  openai: 12h
```

实例默认使用 **提供商默认**（`true`）。设置 `auto_prompt_cache: false` 可停止为所有模型添加默认缓存设置。Anthropic 选项适用于 Anthropic Messages 和 OpenRouter 的 Claude 路由；OpenAI 选项适用于 OpenAI Responses 和 Chat Completions API。可用的保留时长因模型和 API 而异。

打开单个模型的 **模型默认设置 → 提示词缓存** 可以覆盖实例策略。**自动选择** 继承实例设置，**禁用** 写入 `cache: false`。可选的保留时长由路由决定。已有 YAML 策略不在选项范围内时，编辑器会显示 **自定义**；切换模式只会替换该模型的缓存设置。Anthropic 分块缓存优先采用显式配置的分块值；提供方适配器可能延长前面断点的保留时长，以匹配后面的断点。

使用 `settings` 传递提供方原生参数（`max_tokens`、`temperature`、`thinking`、`openai_reasoning_effort`、`anthropic_thinking`、`google_thinking_config`、`service_tier`、`openai_transport: websocket|http`、`extra_headers`、`extra_body`）。

在 OpenAI 或 Codex 连接中，打开单个模型的 **模型默认设置 → 服务速度** 可选择 **提供商默认**（移除 `openai_service_tier` 和 `service_tier`）、**标准**（写入 `openai_service_tier: default`）或 **快速（优先处理）**（写入 `openai_service_tier: priority`）。Codex 订阅请求会将顶层 `auto` 省略为提供方默认行为，同时保留 `default`、`priority` 等显式档位以及原始 `extra_body.service_tier` 覆写。

使用 `model_configuration.base_url` 配置自定义 HTTP/API 密钥端点或网关（例如 `route: google-cloud:<model-id>` 搭配 `base_url: https://gateway.example.com`）。订阅路由与原生 `xai:` gRPC 不支持自定义 `base_url`。

## 订阅登录与 API 密钥

| 提供方         | 登录命令                                | 说明                                       |
| -------------- | --------------------------------------- | ------------------------------------------ |
| API 密钥       | `a13n-harness-ui auth key set <key-id>` | 存入本地密钥库，通过 `credential_ref` 引用 |
| Codex / Grok   | `a13n-harness-ui login codex` / `grok`  | 浏览器 OAuth，支持命名账号组               |
| ChatGPT        | `a13n-harness-ui login chatgpt`         | OAuth 回调 URL 粘贴流程                    |
| GitHub Copilot | `a13n-harness-ui login copilot`         | 使用公开 Copilot App ID 的设备授权流程     |

在 **设置 → 账号与密钥 → 订阅账号** 中，选择 **添加账号** 并登录。添加命名账号后，选好账号组并点击 **加入账号组**，成员变更会立即保存。也可以暂时跳过，或新建账号组，检查成员和顺序后再保存。打开 **模型**，点击模型下方的账号状态即可查看对应的账号或账号组。

如果 Codex 提示需要重新登录，请选择 **重新登录** 并使用原账号。要切换身份，请选择 **添加账号**。如果只是用量刷新失败，请选择 **重试刷新**。卡片会显示上次获取额度的时间。

请求路由会跳过需要重新登录的账户。如果这个登录是从 CLI 导入的，在此重新登录即可为 Harness UI 建立独立的会话，CLI 的登录保持不变。

### GitHub Copilot 订阅

运行 `a13n-harness-ui login copilot`，打开终端打印的 GitHub 验证链接并输入设备码，无需自行注册 OAuth App。模型配置使用 `route: github-copilot:<model-id>` 与 `authentication: {kind: copilot_subscription}`。

### Google AI Plan 订阅

Google 的 [Ultra 试点](https://aistudio.google.com/docs/google-ai-plan-in-other-apps)仅面向列名应用，截至 2027 年 1 月 9 日（参见[公告](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)）。Agent Foundation 未列入名单。自有应用尚未获得 Google 批准时，请使用 Gemini API 密钥。详细规则和源码参考见[试点资格、额度和参考实现](../a13n-harness/model-authentication.md#google-ai-plan-subscription)。

自有应用获批后，前往 **设置 → 账号与密钥 → 订阅账号**，打开 Google AI Plan 账号，选择**配置**，保存该应用获批的 OAuth 客户端。然后选择**连接账号**，使用符合资格的个人 Ultra 账号登录。远程 Host 可使用手动回调，粘贴浏览器中完整的回环 URL。**清除已保存的客户端**会恢复部署默认值（`A13N_GOOGLE_AI_PLAN_CLIENT_ID` 和 `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`）。每七天重新连接；收到 `invalid_grant` 或 `invalid_dpop_proof` 时也要重新登录。

在 **配置 → 请求头**中可选填 `User-Agent`，也可逐条添加、修改或删除请求头。已有请求头的值留空即可保留。要恢复部署默认值，请选择**重置请求头**，再点**保存**。已保存的请求头值存放在 Host 私有存储中，表单不会显示。修改请求头不会影响登录授权。

获准应用和模型共用一个独立于 Antigravity 的月额度池。适用 [Google 非付费服务条款](https://aistudio.google.com/docs/terms#unpaid-services)；Google 可能记录提示词、代码上下文、工具调用及响应，用于改进产品和模型。请勿发送机密或受法规约束的代码。系统不会自动改用付费 Gemini API 密钥。

### 账号存储位置

凭据与订阅组（`subscription_groups/*.yaml`）均存放在 Harness UI 状态目录（默认 `~/.a13n-harness-ui/`）中并受仅属主可读权限保护。切勿将原始 API 密钥或 OAuth Token 写入 YAML。

### 媒体理解默认模型

当当前模型不支持原生读取图片、音频或视频时，可在 **Settings → Models**（或 TUI `/model defaults`）中配置 `a13n-harness-ui.yaml` 下的 `media_understanding.image`、`.audio` 和 `.video` 回退模型 ID。
