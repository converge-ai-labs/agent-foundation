---
title: Model authentication and HTTP clients
sidebarTitle: Authentication and HTTP clients
description: Integrate OAuth subscription flows (Codex, ChatGPT, Grok, GitHub Copilot), coordinate credential refresh, and manage custom HTTP client lifecycles.
---

Use this guide when embedding OAuth subscription login and custom model HTTP clients into your own Host. For ready-made local CLI/WebUI login, use [Harness UI Models and authentication](../a13n-harness-ui/models-and-authentication.md).

Keep access, refresh, and ID tokens in Host-owned storage—never in `AgentSpec`, `HarnessState`, or trace attributes—and return authenticated Models from your [Run resolver](models.md#model-selection).

## Codex OAuth and `CodexRequestModel`

Use `CodexLoginFlow` (local callback) or `CodexDeviceAuthorizationFlow` (headless device code), then build `CodexRequestModel` with an `OpenAICodexCredentialSource`:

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

Pass the raw `thread_id` (Harness derives [UUID v5 session affinity](models.md#model-request-affinity) automatically). Set `openai_transport="websocket"` in Model settings to opt into Responses WebSocket transport with HTTP fallback.

## Grok, GitHub Copilot, and ChatGPT subscriptions

- **Grok (`a13n_harness.providers.model.oauth`):** Authenticate via `GrokOAuthFlow.discover(...)` or `GrokDeviceAuthorizationFlow.start(...)`, wrap your `load`/`save` store in `ProcessGrokCredentialSource(store)` (or implement atomic `load`/`rotate` across processes), and construct `build_grok_model(model_name, credential_source=source)`.
- **GitHub Copilot:** Run `GitHubCopilotOAuthFlow` (see [Copilot login](../a13n-harness-ui/models-and-authentication.md#github-copilot-subscription)), convert the grant once via `CopilotCredentials.issued(grant, account_id=..., client_id=...)`, wrap in `ProcessCopilotCredentialSource`, and call `build_copilot_model(model_name, credential_source=source)`.
- **ChatGPT:** Run `OpenAIChatGPTOAuthFlow(app_name=..., host_id=..., redirect_uri="http://127.0.0.1:1456/auth/callback")` and pass `OpenAIChatGPTProvider(credential_source=source)` to `OpenAIResponsesModel`.

| Public auth exception        | Meaning                                                    |
| ---------------------------- | ---------------------------------------------------------- |
| `ModelAuthenticationError`   | Provider rejected authentication (safe for UI display)     |
| `CredentialRefreshError`     | Refresh grant was rejected or expired                      |
| `DeviceAuthorizationError`   | Device flow ended as `expired`, `denied`, or `unsupported` |
| `CredentialPersistenceError` | Rotated credentials failed to persist before use           |

## Google AI Plan subscription

Google's [AI Studio guide](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) and [December 9 announcement](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/) describe a 30-day pilot through January 9, 2027, for Amp, Vercel fx, Nous Research Hermes Agent, Stencil Labs omp, OpenClaw, OpenCode, and Earendil Pi. Google's [FAQ](https://aistudio.google.com/docs/google-ai-plan-in-other-apps#faq-unlisted-apps) permits only the listed apps and excludes unofficial plugins and proxies. Agent Foundation is not listed; use a Gemini API key unless Google has approved your own application's registration and use.

- **Eligibility:** Use a personal `@gmail.com` account that pays for Google AI Ultra as an individual or family plan manager, with age verified as 18 or older and a region supporting both Ultra and Gemini API. Shared family members, Pro, Plus, Workspace, Education, and Ultra for Business are ineligible. A non-paying family member may still be blocked when they hold a separate Ultra subscription.
- **Quota:** Eligible apps and models draw from one monthly allowance, separate from Antigravity, the Gemini app, and AI Studio. Switching models does not restore an exhausted allowance. A one-minute burst limit can be retried after 15–60 seconds; zero-quota and unsupported features such as Google Search grounding are terminal. Configure a separate API-key provider when needed; there is no automatic paid fallback.
- **Data:** The [Unpaid Services terms](https://aistudio.google.com/docs/terms#unpaid-services) apply. Google may log prompts, code context, tool calls, and responses and use them to improve products and models. Keep confidential and regulated code out of this route.

For a Google-approved integration, construct the registration with `GoogleAIPlanClient.configured(client_id, client_secret)` or `GoogleAIPlanClient.from_environment()` (`A13N_GOOGLE_AI_PLAN_CLIENT_ID` and `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Bind `GoogleAIPlanCredentialSource` to the verified account and keep the DPoP key and the grant in private storage on the machine that performed sign-in. Google requires reconnection every seven days. A refresh `invalid_grant` or `invalid_dpop_proof` also requires signing in again on that machine; incomplete consent requires approving the Gemini permission.

Configure inference with `GoogleAIPlanProvider(..., user_agent=..., headers=...)`, or use `configuration.user_agent` and `extra_headers` when building from the provider definition. Unset values can inherit `A13N_GOOGLE_AI_PLAN_USER_AGENT` and `A13N_GOOGLE_AI_PLAN_EXTRA_HEADERS` (a JSON object of header names to string values); an explicit empty header map suppresses the header fallback. The default user agent is `agent-foundation/<version>`. The settings apply only to inference and cannot be changed by a Model or request context. Harness supplies the authorization, protocol, and routing headers itself.

### Pilot implementation references

The following release sources record the application identities and header handling of the six open-source pilot apps. They are implementation reference points, not Google's registration requirements. Amp is listed by Google; no public source for its integration was found.

| App                                                                                                                                      | OAuth registration                                                                                                                               | Inference headers                                                                                                                                  | Default `User-Agent`                           |
| ---------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| OpenClaw `v2026.12.7`                                                                                                                    | [Source](https://github.com/openclaw/openclaw/blob/v2026.12.7/extensions/google/plan-oauth.ts#L43-L53)                                           | [Source](https://github.com/openclaw/openclaw/blob/v2026.12.7/packages/ai/src/providers/google-interactions-request.ts#L32-L46)                    | `openclaw/<version>`                           |
| Pi `v1.9.0`                                                                                                                              | [Source](https://github.com/earendil-works/pi/blob/v1.9.0/packages/coding-agent/src/core/client-identity.ts#L4-L25)                              | [Source](https://github.com/earendil-works/pi/blob/v1.9.0/packages/ai/src/utils/identity.ts#L61-L82)                                               | `pi/<version> (<platform>; <runtime>; <arch>)` |
| OpenCode `v2.5.1`                                                                                                                        | [Source](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L26-L32)                          | [Source](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L175-L190)                          | `opencode/<semver>`                            |
| Vercel fx `v0.0.20`                                                                                                                      | [Source](https://github.com/vercel-labs/fx/blob/v0.0.20/src/core/auth/google_oauth.zig#L51-L66)                                                  | [Source](https://github.com/vercel-labs/fx/blob/v0.0.20/src/gateway/google_gemini.zig#L1959-L1979)                                                 | `fx/<app_version>`                             |
| Nous Hermes `v1.0.0` ([official plugin pin](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/plugin-catalog/google.yaml#L1-L13)) | [Source](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_auth.py#L205-L237) | [Source](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_client.py#L235-L244) | `hermes-agent/<base_version>`                  |
| Stencil omp `v19.4.10`                                                                                                                   | [Source](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/registry/oauth/google-ai-ultra.ts#L38-L47)                            | [Source](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/providers/google-interactions.ts#L812-L842)                             | `omp/<semver>`                                 |

## Manage a Model HTTP client and retry layers

Use `create_model_http_client()` to own an `httpx2.AsyncClient` with bounded timeouts and transport retries (`429, 502, 503, 504`):

```python
from a13n_harness.models import ModelHttpRetryConfig, create_model_http_client

async with create_model_http_client(
    timeout=120,
    connect=5,
    retry=ModelHttpRetryConfig(attempts=3, max_wait_seconds=30.0),
) as client:
    # Construct your native Provider with client and await the Run inside this scope.
    ...
```

See [outbound HTTP proxies](models.md#outbound-http-proxies) and [TLS verification](models.md#outbound-tls-verification) for network routing. Budget HTTP transport retries (`ModelHttpRetryConfig`), Agent-loop validation retries (`AgentSpec.retries`), and interrupted-stream recovery (`ModelRecoveryPolicy`) deliberately so a single failure does not multiply retries across layers.
