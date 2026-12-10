---
title: 模型认证与 HTTP 客户端
sidebarTitle: 认证与 HTTP 客户端
description: 在自有宿主中集成 OAuth 订阅流程（Codex、ChatGPT、Grok、GitHub Copilot），协调凭据刷新并管理自定义 HTTP 客户端生命周期。
---

本指南适用于在自有宿主应用中集成 OAuth 订阅登录与自定义模型 HTTP 客户端。若直接使用本地 CLI/WebUI 登录，请参阅 [Harness UI 模型与认证](../a13n-harness-ui/models-and-authentication.md)。

访问令牌、刷新令牌与 ID Token 应保存在宿主存储中——切勿放入 `AgentSpec`、`HarnessState` 或追踪属性——并通过[运行解析器](models.md#model-selection)返回已认证的 Model 实例。

## Codex OAuth 与 `CodexRequestModel`

使用 `CodexLoginFlow`（本地浏览器回调）或 `CodexDeviceAuthorizationFlow`（无头设备码）完成授权，随后配合 `OpenAICodexCredentialSource` 构造 `CodexRequestModel`：

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.models.codex import CodexRequestModel
from a13n_harness.providers.model.oauth import CodexDeviceAuthorizationFlow


async def device_login(show_device_code, publish_login):
    auth = await CodexDeviceAuthorizationFlow.start()
    await show_device_code(auth.verification_uri, auth.user_code)
    await publish_login(await auth.wait_for_login())


async def run_codex(prompt: str, *, model_name: str, source) -> str:
    async def resolve(context, model_id):
        return CodexRequestModel(
            model_name,
            credential_source=source,
            thread_id=context.deps.thread_id,
        )

    executable = HarnessBuilder().build(AgentSpec(model="logical:codex"), output_type=str)
    result = await executable.run(prompt, bindings=RunBindings.embedded(model_resolver=resolve))
    return result.output_or_raise()
```

直接传入原始 `thread_id`（Harness 会自动派生 [UUID v5 会话亲和键](models.md#model-request-affinity)）。在模型设置中指定 `openai_transport="websocket"` 可启用带 HTTP 回退的 Responses WebSocket 传输。

## Grok、GitHub Copilot 与 ChatGPT 订阅

- **Grok（`a13n_harness.providers.model.oauth`）：** 通过 `GrokOAuthFlow.discover(...)` 或 `GrokDeviceAuthorizationFlow.start(...)` 登录，使用 `ProcessGrokCredentialSource(store)` 包装存储（或多进程下实现原子的 `load`/`rotate`），并调用 `build_grok_model(model_name, credential_source=source)`。
- **GitHub Copilot：** 运行 `GitHubCopilotOAuthFlow`（交互流程见 [Copilot 登录](../a13n-harness-ui/models-and-authentication.md#github-copilot-subscription)），调用 `CopilotCredentials.issued(grant, account_id=..., client_id=...)` 转换授权，经 `ProcessCopilotCredentialSource` 包装后传入 `build_copilot_model(model_name, credential_source=source)`。
- **ChatGPT：** 使用 `OpenAIChatGPTOAuthFlow(app_name=..., host_id=..., redirect_uri="http://127.0.0.1:1456/auth/callback")` 登录，并将 `OpenAIChatGPTProvider(credential_source=source)` 传给 `OpenAIResponsesModel`。

| 公开认证异常                 | 含义                                                 |
| ---------------------------- | ---------------------------------------------------- |
| `ModelAuthenticationError`   | 提供方拒绝认证（可安全展示给前端）                   |
| `CredentialRefreshError`     | 刷新令牌被拒绝或已失效                               |
| `DeviceAuthorizationError`   | 设备码流程终止（`expired`、`denied`、`unsupported`） |
| `CredentialPersistenceError` | 轮换后的凭据在使用前持久化失败                       |

## Google AI Plan 订阅

Google 的 [AI Studio 指南](https://aistudio.google.com/docs/google-ai-plan-in-other-apps)和 [12 月 9 日公告](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)介绍了为期 30 天、截至 2027 年 1 月 9 日的试点。参与应用为 Amp、Vercel fx、Nous Research Hermes Agent、Stencil Labs omp、OpenClaw、OpenCode 和 Earendil Pi。[官方常见问题](https://aistudio.google.com/docs/google-ai-plan-in-other-apps#faq-unlisted-apps)限定使用列名应用，排除非官方插件和代理。Agent Foundation 未列入名单；如果自有应用尚未获得 Google 的注册和使用批准，请使用 Gemini API 密钥。

- **资格：** 使用本人付费或由本人担任付费家庭管理员的个人 Google AI Ultra 订阅，账号必须为 `@gmail.com`，已验证年满 18 岁，且所在地区同时支持 Ultra 和 Gemini API。家庭共享成员、Pro、Plus、Workspace、Education 和 Ultra for Business 不适用。非付费家庭成员即使另有个人 Ultra 订阅，也可能无法授权。
- **额度：** 获准应用和模型共用一个月额度池，与 Antigravity、Gemini 应用、AI Studio 的额度分开。月额度用完后，切换模型不会恢复可用额度。遇到一分钟突发限流时，等 15–60 秒再试；零额度及 Google Search grounding 等不支持的功能不会重试。如需继续，请另行配置 API 密钥 provider，系统不会自动切换到付费路径。
- **数据：** 适用 [Google 非付费服务条款](https://aistudio.google.com/docs/terms#unpaid-services)。Google 可能记录提示词、代码上下文、工具调用和响应，用于改进产品和模型。请勿通过这一路径发送机密或受法规约束的代码。

自有应用获批后，可用 `GoogleAIPlanClient.configured(client_id, client_secret)` 提供注册信息，或设置 `A13N_GOOGLE_AI_PLAN_CLIENT_ID` 和 `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET` 后调用 `GoogleAIPlanClient.from_environment()`。将 `GoogleAIPlanCredentialSource` 绑定到已验证的账号，并在发起登录的机器上私密保存授权和 DPoP 密钥。Google 要求每七天重新连接；刷新返回 `invalid_grant` 或 `invalid_dpop_proof` 时，也要在同一台机器上重新登录。授权不完整时，请重新登录并同意 Gemini 权限。

用 `GoogleAIPlanProvider(..., user_agent=..., headers=...)` 设置推理请求，或在 provider 定义中使用 `configuration.user_agent` 和 `extra_headers`。未设置时可继承 `A13N_GOOGLE_AI_PLAN_USER_AGENT` 和 `A13N_GOOGLE_AI_PLAN_EXTRA_HEADERS`（名称映射到字符串值的 JSON 对象）；显式配置空请求头映射会禁用环境变量的请求头默认值。默认 `User-Agent` 为 `agent-foundation/<version>`。设置仅用于推理，模型和请求上下文无法覆盖。认证、协议和路由请求头由 Harness 生成。

### 试点应用实现参考

下表记录六款开源试点应用在固定版本中的注册位置和推理请求头。表中是实现参考，Google 的注册要求以官方材料为准。Amp 也在试点名单中，未找到该集成的公开源码。

| 应用                                                                                                                              | OAuth 注册                                                                                                                                     | 推理请求                                                                                                                                         | 默认 `User-Agent`                              |
| --------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------- |
| OpenClaw `v2026.12.7`                                                                                                             | [源码](https://github.com/openclaw/openclaw/blob/v2026.12.7/extensions/google/plan-oauth.ts#L43-L53)                                           | [源码](https://github.com/openclaw/openclaw/blob/v2026.12.7/packages/ai/src/providers/google-interactions-request.ts#L32-L46)                    | `openclaw/<version>`                           |
| Pi `v1.9.0`                                                                                                                       | [源码](https://github.com/earendil-works/pi/blob/v1.9.0/packages/coding-agent/src/core/client-identity.ts#L4-L25)                              | [源码](https://github.com/earendil-works/pi/blob/v1.9.0/packages/ai/src/utils/identity.ts#L61-L82)                                               | `pi/<version> (<platform>; <runtime>; <arch>)` |
| OpenCode `v2.5.1`                                                                                                                 | [源码](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L26-L32)                          | [源码](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L175-L190)                          | `opencode/<semver>`                            |
| Vercel fx `v0.0.20`                                                                                                               | [源码](https://github.com/vercel-labs/fx/blob/v0.0.20/src/core/auth/google_oauth.zig#L51-L66)                                                  | [源码](https://github.com/vercel-labs/fx/blob/v0.0.20/src/gateway/google_gemini.zig#L1959-L1979)                                                 | `fx/<app_version>`                             |
| Nous Hermes `v1.0.0` ([官方插件版本](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/plugin-catalog/google.yaml#L1-L13)) | [源码](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_auth.py#L205-L237) | [源码](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_client.py#L235-L244) | `hermes-agent/<base_version>`                  |
| Stencil omp `v19.4.10`                                                                                                            | [源码](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/registry/oauth/google-ai-ultra.ts#L38-L47)                            | [源码](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/providers/google-interactions.ts#L812-L842)                             | `omp/<semver>`                                 |

## 管理模型 HTTP 客户端与重试层级

使用 `create_model_http_client()` 创建带超时和传输重试（`429, 502, 503, 504`）的 `httpx2.AsyncClient`：

```python
from a13n_harness.models import ModelHttpRetryConfig, create_model_http_client

async with create_model_http_client(
    timeout=120,
    connect=5,
    retry=ModelHttpRetryConfig(attempts=3, max_wait_seconds=30.0),
) as client:
    # 在该上下文内构造原生 Provider 并等待 Run 完成
    ...
```

网络路由与证书配置见[出站 HTTP 代理](models.md#outbound-http-proxies)与 [TLS 验证](models.md#outbound-tls-verification)。请统筹规划 HTTP 传输重试（`ModelHttpRetryConfig`）、智能体循环校验重试（`AgentSpec.retries`）与流中断恢复（`ModelRecoveryPolicy`），避免单次故障在多层之间叠加重试。
