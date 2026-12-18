---
title: 모델과 인증
description: Harness UI에서 API 키와 Codex, ChatGPT, Grok, GitHub Copilot OAuth 구독을 연결하고 추론 수준과 컨텍스트 창을 설정합니다.
---

\*\*모델(Model)\*\*은 요청 설정을 포함해 재사용할 수 있는 제공업체 연결(`models/*.yaml`)입니다. \*\*에이전트(Agent)\*\*는 ID로 모델을 선택하고 지침과 도구를 더합니다. 자격 증명은 YAML과 분리해 저장합니다.

## 모델 생성 및 관리

WebUI의 **Settings → Models** 또는 CLI에서 새 모델을 추가합니다.

```console
a13n-harness-ui add model
```

1. API 제공업체와 프로토콜을 선택하거나 ChatGPT, Codex, Grok, GitHub Copilot 구독을 선택합니다.
2. 저장한 키를 선택하거나 새 키를 입력하고, 환경 변수를 참조하거나 구독 계정 그룹을 선택해 자격 증명을 연결합니다.
3. 제안된 모델을 선택하거나 제공업체의 모델 ID를 입력합니다. 추론, 속도 티어, 컨텍스트 예산의 기본값을 검토하고 저장합니다.
4. 대화에서 모델을 선택합니다(TUI의 `/model` 또는 WebUI 입력창 하단). 짧은 프롬프트를 보내 연결을 확인합니다.

WebUI에서 모델을 열고 **Model defaults → Context**로 이동해 **Context budget**(Harness가 컨텍스트 관리에 사용하는 작업 토큰 예산), **Auto-compaction threshold**(기본값 90%), **Context reminder threshold**(기본값 65%)를 지정합니다. 임곗값을 지우면 기본값으로 돌아갑니다. 컨텍스트 창의 크기를 알 수 있으면 편집기에 대략적인 토큰 수를 표시합니다.

TUI에서는 다음 명령을 사용할 수 있습니다.

| 명령                                 | 동작                                             |
| ------------------------------------ | ------------------------------------------------ |
| `/agent` 또는 `/agent agent-primary` | 에이전트 설정 전체를 선택합니다.                 |
| `/model` 또는 `/model model-primary` | 모델을 재정의하고 프로젝트에 선택을 기억합니다.  |
| `/model default`                     | 모델 재정의와 프로젝트에 저장된 선택을 지웁니다. |
| `/thinking` / `/thinking default`    | 다음 실행의 추론 수준을 확인하거나 초기화합니다. |
| `/status`                            | 현재 에이전트, 모델, 사용량을 확인합니다.        |

## Codex 모델 예제

1. `a13n-harness-ui login codex`로 로그인합니다.
2. 루트 설정(`a13n-harness-ui config path`) 옆에 `models/codex.yaml`을 저장합니다.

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

3. `a13n-harness-ui config validate`를 실행한 뒤 `/model model-codex`로 모델을 선택하고 프롬프트를 보내 봅니다.

Codex 구독 모델은 제공업체의 기본 추론 모드를 사용합니다. Harness UI는 **Reasoning mode**를 숨기며, 전송하거나 다시 시도할 때 이전에 고른 Pro 또는 Standard 값을 무시합니다. 추론 수준과 속도는 계속 조정할 수 있습니다. 명시적 추론 모드는 이를 지원하는 OpenAI Responses API 모델에서 선택할 수 있습니다.

## 모델 파일 참조

모든 모델 파일에는 `schema_version: "1"`, `kind: model`, 고유한 `model-` ID, `name`이 필요합니다.

| 필드                    | 기본값 | 용도                                                |
| ----------------------- | ------ | --------------------------------------------------- |
| `route`                 | 필수   | 제공업체와 모델 ID(예: `openai-responses:gpt-5`)    |
| `authentication`        | 필수   | 라우트에 맞는 자격 증명 출처                        |
| `settings`              | `{}`   | 요청 매개변수(추론, `max_tokens`, `temperature` 등) |
| `model_configuration`   | `{}`   | 연결 설정(`base_url`, `session_affinity_header`)    |
| `model_characteristics` | `null` | 로컬 컨텍스트 예산, 압축 임곗값, 미디어 정책        |

API 키 인증에는 환경 변수 또는 저장된 키(`a13n-harness-ui auth key set key-primary`)를 사용할 수 있습니다.

```yaml
authentication:
  kind: api_key
  env: OPENAI_API_KEY # or credential_ref: key-primary
```

구독 인증의 유형은 `chatgpt_subscription`, `codex_subscription`, `grok_subscription`, `copilot_subscription`입니다. Codex와 Grok에는 선택적으로 `group`을 지정할 수 있습니다.

### 컨텍스트 및 입력 유형 정책

`model_characteristics`에서 로컬 예산과 미디어 기능을 설정합니다.

| 필드                                     | 기본값     | 의미                                                                                                              |
| ---------------------------------------- | ---------- | ----------------------------------------------------------------------------------------------------------------- |
| `context_window_tokens`                  | `null`     | 로컬 작업 컨텍스트 예산                                                                                           |
| `proactive_context_management_threshold` | `0.65`     | 도구 결과가 나온 뒤 알림을 표시할 컨텍스트 사용 비율. 알림을 끄려면 `null`.                                       |
| `compact_threshold`                      | `0.90`     | 컨텍스트 압축을 시작할 사용 비율                                                                                  |
| `capabilities`                           | `[]`       | 바이너리 입력 유형: `image_understanding`, `audio_understanding`, `video_understanding`, `document_understanding` |
| `image_input`                            | 기본 설정  | 이미지 제한(`max_images`, `image_retention_ratio`, `max_image_bytes`, `support_gif`). 끄려면 `null`.              |
| `video_input.max_video_bytes`            | `10485760` | 동영상별 및 요청별 Base64 인코딩 동영상 예산                                                                      |
| `audio_input.max_audio_bytes`            | `10485760` | 파일별 및 요청별 Base64 인코딩 오디오 예산                                                                        |

## 네이티브 요청 및 연결 설정

**Settings → Models → Prompt caching**에서 인스턴스 기본값을 정하고 Anthropic과 OpenAI의 보존 기간을 각각 선택합니다. **Follow default**는 인스턴스 설정을 상속하고 **Off**는 해당 제공업체에 기본값을 추가하지 않습니다. `a13n-harness-ui.yaml`의 동일한 설정은 다음과 같습니다.

```yaml
auto_prompt_cache:
  anthropic: 5m
  openai: 12h
```

기본값은 **Provider default**(`true`)입니다. 모든 모델에 기본값을 추가하지 않으려면 `auto_prompt_cache: false`로 설정합니다. Anthropic 설정은 Anthropic Messages와 OpenRouter Claude 라우트에, OpenAI 설정은 OpenAI Responses 및 Chat Completions API에 적용됩니다. 사용 가능한 보존 기간은 모델과 API에 따라 다릅니다.

모델의 **Model defaults → Prompt caching**에서 인스턴스 정책을 재정의합니다. **Automatic**은 해당 정책을 상속하고 **Disabled**는 `cache: false`를 기록합니다. 선택 가능한 보존 옵션은 라우트가 정합니다. YAML에 해당 옵션으로 표현할 수 없는 정책이 있으면 편집기에 **Custom**으로 표시됩니다. 다른 모드를 선택하면 모델의 캐시 설정만 바뀝니다. Anthropic 블록 캐시에서는 직접 작성한 블록 설정이 우선합니다. 제공업체 어댑터는 앞쪽 브레이크포인트의 보존 기간을 뒤쪽 브레이크포인트에 맞춰 늘릴 수 있습니다.

제공업체 매개변수(`max_tokens`, `temperature`, `thinking`, `openai_reasoning_effort`, `anthropic_thinking`, `google_thinking_config`, `service_tier`, `openai_transport: websocket|http`, `extra_headers`, `extra_body`)는 `settings`에 지정합니다.

OpenAI 또는 Codex 연결에서는 모델의 **Model defaults → Service speed**에서 **Provider default**(`openai_service_tier` 및 `service_tier` 생략), **Standard**(`openai_service_tier: default`), **Fast - priority usage**(`openai_service_tier: priority`)를 선택합니다. Codex 구독 요청에서는 제공업체 기본값인 최상위 `auto`를 생략하며, 명시한 `default`, `priority` 같은 티어와 `extra_body.service_tier` 재정의는 유지합니다.

사용자 지정 HTTP 또는 API 키 엔드포인트와 게이트웨이에는 `model_configuration.base_url`을 사용합니다. 예를 들어 `route: google-cloud:<model-id>`와 `base_url: https://gateway.example.com`을 지정할 수 있습니다. 구독 라우트와 네이티브 `xai:` gRPC는 사용자 지정 `base_url`을 받지 않습니다.

## 구독 로그인과 API 키

| 제공업체       | 로그인 명령                             | 비고                                                     |
| -------------- | --------------------------------------- | -------------------------------------------------------- |
| API 키         | `a13n-harness-ui auth key set <key-id>` | 로컬 키 저장소에 저장하고 `credential_ref`로 참조합니다. |
| Codex / Grok   | `a13n-harness-ui login codex` / `grok`  | 브라우저 OAuth. 이름이 지정된 계정 그룹을 지원합니다.    |
| ChatGPT        | `a13n-harness-ui login chatgpt`         | OAuth 콜백 URL을 붙여 넣는 방식입니다.                   |
| GitHub Copilot | `a13n-harness-ui login copilot`         | 공개 Copilot 앱 ID를 사용하는 기기 승인 방식입니다.      |

Codex가 승인을 거부했다면 **Settings → Accounts → Subscription accounts**에서 **Sign in again**을 선택합니다. 사용량 갱신만 실패했다면 **Retry refresh**를 선택합니다. 카드에는 저장된 할당량을 마지막으로 가져온 시간이 표시됩니다.

Harness UI는 요청을 라우팅할 때 재인증이 필요한 계정을 건너뜁니다. CLI에서 가져온 로그인이라면 여기서 로그인해 독립된 Harness UI 세션을 만들고 CLI 로그인은 그대로 유지합니다.

### GitHub Copilot 구독

`a13n-harness-ui login copilot`을 실행하고 출력된 GitHub 인증 URL을 열어 기기 코드를 입력합니다. 사용자 지정 OAuth 앱 등록은 필요하지 않습니다. `authentication: {kind: copilot_subscription}`과 함께 `route: github-copilot:<model-id>`를 사용합니다.

### Google AI Plan 구독

Google의 [Ultra 파일럿](https://aistudio.google.com/docs/google-ai-plan-in-other-apps)은 2027년 1월 9일까지 등록된 앱으로 제한됩니다([발표](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)). Agent Foundation은 목록에 없습니다. 자체 앱에 대한 Google 승인 없이 Gemini를 사용하려면 Gemini API 키를 설정합니다. [파일럿 자격, 할당량, 참조 구현](../a13n-harness/model-authentication.md#google-ai-plan-subscription)을 확인합니다.

승인된 통합이라면 **Settings → Accounts & keys → Subscription accounts**를 엽니다. Google AI Plan 계정의 **Configure**를 선택해 앱의 승인된 OAuth 클라이언트 ID와 시크릿을 저장합니다. 이후 **Connect account**를 선택하고 자격을 갖춘 개인 Ultra 구독자로 로그인합니다. 원격 호스트라면 수동 콜백을 사용하고 브라우저의 전체 루프백 URL을 붙여 넣습니다. **Clear saved client**는 배포에 지정된 쌍(`A13N_GOOGLE_AI_PLAN_CLIENT_ID`, `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`)으로 복원합니다. 7일마다 또는 Google이 `invalid_grant`, `invalid_dpop_proof`로 승인을 거부할 때 다시 연결합니다.

**Configure → Request headers**에서 선택적으로 `User-Agent`를 설정하고 개별 헤더를 추가, 편집, 삭제할 수 있습니다. 기존 값을 유지하려면 헤더 값을 비워 둡니다. 배포 기본값으로 돌아가려면 **Reset headers**를 선택한 후 **Save**를 누릅니다. 저장한 값은 호스트의 비공개 저장소에 유지되며 화면에 표시되지 않습니다. 헤더를 바꿔도 로그인은 유지됩니다.

월간 할당량은 적격 앱과 모델 간에 공유되며 Antigravity와는 별개입니다. Google의 [무료 서비스 약관](https://aistudio.google.com/docs/terms#unpaid-services)이 적용됩니다. 프롬프트, 코드 컨텍스트, 도구 호출, 응답이 기록되어 제품과 모델 개선에 사용될 수 있습니다. 기밀 코드나 규제 대상 코드는 사용하지 않습니다. 유료 Gemini API 키로 자동 전환하지 않습니다.

### 계정 저장 위치

자격 증명과 구독 그룹(`subscription_groups/*.yaml`)은 Harness UI 상태 디렉터리(기본값 `~/.a13n-harness-ui/`)에 저장되며 파일 권한은 소유자에게만 부여됩니다. API 키나 OAuth 토큰 원문을 YAML에 넣지 않습니다.

### 미디어 이해 기본값

현재 모델이 이미지, 오디오, 동영상을 자체적으로 읽을 수 없다면 **Settings → Models** 또는 TUI의 `/model defaults`에서 대체 모델 ID를 지정합니다. `a13n-harness-ui.yaml`에서는 `media_understanding.image`, `.audio`, `.video`에 해당합니다.
