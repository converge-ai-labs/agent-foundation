---
title: 모델 인증과 HTTP 클라이언트
sidebarTitle: 인증과 HTTP 클라이언트
description: Codex, ChatGPT, Grok, GitHub Copilot 구독의 OAuth 흐름을 연동하고 자격 증명 갱신과 사용자 정의 HTTP 클라이언트의 생명주기를 관리합니다.
---

OAuth 구독 로그인과 사용자 정의 모델 HTTP 클라이언트를 자체 호스트에 내장할 때 이 가이드를 따르세요. 로컬 CLI와 WebUI에서 바로 사용할 수 있는 로그인은 [Harness UI 모델과 인증](../a13n-harness-ui/models-and-authentication.md)을 참고하세요.

액세스 토큰, 갱신 토큰, ID 토큰은 `AgentSpec`, `HarnessState`, 추적 속성과 분리해 호스트가 관리하는 저장소에 보관하세요. 인증된 모델은 [실행별 모델 리졸버](models.md#model-selection)에서 반환합니다.

## Codex OAuth와 `CodexRequestModel`

`CodexLoginFlow`(로컬 콜백) 또는 `CodexDeviceAuthorizationFlow`(헤드리스 디바이스 코드)로 로그인하고 `OpenAICodexCredentialSource`로 `CodexRequestModel`을 빌드하세요.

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

원래 `thread_id`를 그대로 전달하면 Harness가 [UUID v5 세션 선호도](models.md#model-request-affinity)를 자동으로 도출합니다. HTTP 폴백이 있는 Responses WebSocket 전송을 사용하려면 모델 설정에서 `openai_transport="websocket"`을 지정합니다.

## Grok, GitHub Copilot, ChatGPT 구독

- **Grok(`a13n_harness.providers.model.oauth`):** `GrokOAuthFlow.discover(...)` 또는 `GrokDeviceAuthorizationFlow.start(...)`로 인증합니다. `load`/`save` 저장소를 `ProcessGrokCredentialSource(store)`로 감싸거나 프로세스 간 원자적 `load`/`rotate`를 구현한 뒤 `build_grok_model(model_name, credential_source=source)`으로 모델을 만듭니다.
- **GitHub Copilot:** `GitHubCopilotOAuthFlow`를 실행합니다([Copilot 로그인](../a13n-harness-ui/models-and-authentication.md#github-copilot-subscription) 참고). 발급된 권한을 `CopilotCredentials.issued(grant, account_id=..., client_id=...)`로 한 번 변환하고 `ProcessCopilotCredentialSource`로 감싼 뒤 `build_copilot_model(model_name, credential_source=source)`을 호출합니다.
- **ChatGPT:** `OpenAIChatGPTOAuthFlow(app_name=..., host_id=..., redirect_uri="http://127.0.0.1:1456/auth/callback")`를 실행하고 `OpenAIChatGPTProvider(credential_source=source)`를 `OpenAIResponsesModel`에 전달합니다.

| 공개 인증 예외               | 의미                                                                            |
| ---------------------------- | ------------------------------------------------------------------------------- |
| `ModelAuthenticationError`   | 제공자가 인증을 거부했습니다. UI에 표시할 수 있습니다.                          |
| `CredentialRefreshError`     | 갱신 권한이 거부됐거나 만료됐습니다.                                            |
| `DeviceAuthorizationError`   | 디바이스 인증 흐름이 `expired`, `denied`, `unsupported` 중 하나로 종료됐습니다. |
| `CredentialPersistenceError` | 교체한 자격 증명을 사용 전에 영속 저장하지 못했습니다.                          |

## Google AI Plan 구독

Google의 [AI Studio 가이드](https://aistudio.google.com/docs/google-ai-plan-in-other-apps)와 [12월 9일 발표](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)에서는 Amp, Vercel fx, Nous Research Hermes Agent, Stencil Labs omp, OpenClaw, OpenCode, Earendil Pi를 대상으로 2027년 1월 9일까지 진행하는 30일 파일럿을 안내합니다. Google의 [FAQ](https://aistudio.google.com/docs/google-ai-plan-in-other-apps#faq-unlisted-apps)에 따르면 목록에 있는 앱만 허용되며 비공식 플러그인과 프록시는 제외됩니다. Agent Foundation은 목록에 없으므로, 자체 애플리케이션의 등록과 사용을 Google이 승인한 경우를 제외하고 Gemini API 키를 사용하세요.

- **이용 자격:** 개인 사용자 또는 가족 요금제 관리자로 Google AI Ultra를 결제하는 개인 `@gmail.com` 계정이어야 합니다. 만 18세 이상으로 확인돼야 하며, Ultra와 Gemini API를 모두 지원하는 지역에 있어야 합니다. 공유받는 가족 구성원과 Pro, Plus, Workspace, Education, Ultra for Business 사용자는 대상이 아닙니다. 요금을 내지 않는 가족 구성원은 별도 Ultra 구독을 보유해도 차단될 수 있습니다.
- **할당량:** 대상 앱과 모델은 Antigravity, Gemini 앱, AI Studio와 별도로 월간 할당량 하나를 공유합니다. 할당량을 다 쓰면 모델을 바꿔도 복구되지 않습니다. 1분 버스트 제한에 걸리면 15~60초 뒤에 재시도할 수 있지만, 잔여 할당량이 없거나 Google 검색 그라운딩처럼 지원하지 않는 기능이라면 요청이 종료됩니다. 필요하면 별도의 API 키 제공자를 설정하세요. 유료 호출로 자동 전환하지 않습니다.
- **데이터:** [무료 서비스 약관](https://aistudio.google.com/docs/terms#unpaid-services)이 적용됩니다. Google은 프롬프트, 코드 컨텍스트, 도구 호출, 응답을 기록해 제품과 모델 개선에 사용할 수 있습니다. 기밀 코드와 규제 대상 코드는 이 경로로 보내지 마세요.

Google이 승인한 연동이라면 `GoogleAIPlanClient.configured(client_id, client_secret)` 또는 `GoogleAIPlanClient.from_environment()`(`A13N_GOOGLE_AI_PLAN_CLIENT_ID`, `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`)으로 등록 정보를 구성합니다. `GoogleAIPlanCredentialSource`를 확인된 계정에 연결하고 로그인에 사용한 컴퓨터의 비공개 저장소에 DPoP 키와 권한을 보관하세요. Google은 7일마다 다시 연결하도록 요구합니다. 갱신 시 `invalid_grant` 또는 `invalid_dpop_proof`가 반환돼도 같은 컴퓨터에서 다시 로그인해야 합니다. 동의가 완료되지 않았다면 Gemini 권한을 승인합니다.

추론 설정에는 `GoogleAIPlanProvider(..., user_agent=..., headers=...)`를 사용하거나, 제공자 정의에서 빌드할 때 `configuration.user_agent`와 `extra_headers`를 지정합니다. 값을 지정하지 않은 경우 `A13N_GOOGLE_AI_PLAN_USER_AGENT`와 `A13N_GOOGLE_AI_PLAN_EXTRA_HEADERS`(헤더 이름을 문자열 값에 매핑한 JSON 객체)에서 가져올 수 있습니다. 빈 헤더 맵을 명시하면 헤더 폴백을 끕니다. 기본 사용자 에이전트는 `agent-foundation/<version>`입니다. 이 설정은 추론에만 적용되며 모델이나 요청 컨텍스트에서 변경할 수 없습니다. 인가, 프로토콜, 라우팅 헤더는 Harness가 직접 추가합니다.

### 파일럿 구현 참고 자료

다음 릴리스 소스에서 오픈소스 파일럿 앱 6개의 애플리케이션 ID와 헤더 처리 방식을 확인할 수 있습니다. 구현을 참고할 자료이며 Google의 등록 요건은 아닙니다. Amp는 Google 목록에 있지만 연동 소스가 공개된 사례는 확인되지 않았습니다.

| 앱                                                                                                                                          | OAuth 등록                                                                                                                                     | 추론 헤더                                                                                                                                        | 기본 `User-Agent`                              |
| ------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------- |
| OpenClaw `v2026.12.7`                                                                                                                       | [소스](https://github.com/openclaw/openclaw/blob/v2026.12.7/extensions/google/plan-oauth.ts#L43-L53)                                           | [소스](https://github.com/openclaw/openclaw/blob/v2026.12.7/packages/ai/src/providers/google-interactions-request.ts#L32-L46)                    | `openclaw/<version>`                           |
| Pi `v1.9.0`                                                                                                                                 | [소스](https://github.com/earendil-works/pi/blob/v1.9.0/packages/coding-agent/src/core/client-identity.ts#L4-L25)                              | [소스](https://github.com/earendil-works/pi/blob/v1.9.0/packages/ai/src/utils/identity.ts#L61-L82)                                               | `pi/<version> (<platform>; <runtime>; <arch>)` |
| OpenCode `v2.5.1`                                                                                                                           | [소스](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L26-L32)                          | [소스](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L175-L190)                          | `opencode/<semver>`                            |
| Vercel fx `v0.0.20`                                                                                                                         | [소스](https://github.com/vercel-labs/fx/blob/v0.0.20/src/core/auth/google_oauth.zig#L51-L66)                                                  | [소스](https://github.com/vercel-labs/fx/blob/v0.0.20/src/gateway/google_gemini.zig#L1959-L1979)                                                 | `fx/<app_version>`                             |
| Nous Hermes `v1.0.0`([공식 플러그인 고정 버전](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/plugin-catalog/google.yaml#L1-L13)) | [소스](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_auth.py#L205-L237) | [소스](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_client.py#L235-L244) | `hermes-agent/<base_version>`                  |
| Stencil omp `v19.4.10`                                                                                                                      | [소스](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/registry/oauth/google-ai-ultra.ts#L38-L47)                            | [소스](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/providers/google-interactions.ts#L812-L842)                             | `omp/<semver>`                                 |

## 모델 HTTP 클라이언트와 재시도 계층 관리

제한된 타임아웃과 전송 재시도(`429, 502, 503, 504`)를 적용하는 `httpx2.AsyncClient`를 직접 관리하려면 `create_model_http_client()`를 사용합니다.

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

네트워크 라우팅은 [아웃바운드 HTTP 프록시](models.md#outbound-http-proxies)와 [TLS 검증](models.md#outbound-tls-verification)을 참고하세요. 한 번의 실패가 여러 계층에 걸쳐 재시도 횟수를 증폭하지 않도록 HTTP 전송 재시도(`ModelHttpRetryConfig`), 에이전트 루프의 검증 재시도(`AgentSpec.retries`), 중단된 스트림 복구(`ModelRecoveryPolicy`)의 예산을 각각 설정합니다.
