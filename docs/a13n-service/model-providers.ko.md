---
title: 모델 공급자 레퍼런스
description: Service에 OpenAI, Anthropic, Gemini, Bedrock, Vertex AI, Azure, Codex, ChatGPT 및 사용자 지정 게이트웨이를 연결하는 데 필요한 설정을 설명합니다.
---

[모델 사용 방식](models.md)을 정한 뒤 공급자별 설정이 필요할 때 이 레퍼런스를 참고합니다.

## 모델 공급자

1. **Models → Add model**을 엽니다. 비어 있는 워크스페이스에서는 연결 양식이 바로 열립니다. 이미 공급자가 있다면 그중 하나를 선택하거나 **Connect a new provider**를 선택합니다.
2. 공급자 유형을 선택하고 연결 정보를 입력합니다. API 키는 인증 정보 전용 필드에 입력합니다.
3. 공급자를 저장한 뒤 [모델 추가하기](models.md#add-a-model)로 이어서 진행합니다. 나중에 계정을 관리하려면 **Workspace settings → Providers**를 엽니다.

![Console의 모델 공급자 카탈로그](../../.github/assets/console-model-providers.webp)

모델 호출에 사용할 수 있는 API는 공급자 유형에 따라 다릅니다. 각 행의 첫 번째 API가 기본값입니다.

| 공급자 유형                                                        | 모델 API                                                                                                                      |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------- |
| `openai`                                                           | `openai.responses`, `openai.chat_completions`, `openai.realtime`, `openai.live`, [`nexushub.live`](realtime.md#nexushub-live) |
| `azure_openai`                                                     | `openai.responses`, `openai.chat_completions`, `azure.realtime`                                                               |
| `anthropic`                                                        | `anthropic.messages`                                                                                                          |
| `google_gemini`                                                    | `google.generate_content`, `google.realtime`                                                                                  |
| `google_vertex`                                                    | `google.generate_content`                                                                                                     |
| `aws_bedrock`                                                      | `bedrock.converse`, `bedrock_mantle.responses`, `bedrock_mantle.chat_completions`                                             |
| `openrouter`                                                       | `openrouter.chat_completions`                                                                                                 |
| `fireworks`, `together`, `cerebras`, `sambanova`, `vercel`         | `openai.chat_completions`                                                                                                     |
| `xai`                                                              | `openai.chat_completions`, `xai.realtime`                                                                                     |
| `ollama`                                                           | `ollama.chat_completions`                                                                                                     |
| `alibaba_model_studio`, `deepseek`, `moonshot`, `minimax`, `zhipu` | `openai.chat_completions`                                                                                                     |
| `cloudflare_ai_gateway`                                            | `openai.chat_completions`                                                                                                     |
| `typesafe`                                                         | `typesafe.system_one`                                                                                                         |
| `openai_chatgpt`                                                   | `openai.responses`. 아래 절차에 따라 권한을 부여합니다.                                                                       |

실시간 모델은 공식 엔드포인트를 사용합니다. Azure OpenAI의 경우 `resource_endpoint`에 `*.openai.azure.com` 도메인의 주소를 지정합니다. 엔드포인트와 헤더 제한 사항은 [실시간 API(알파)](realtime.md#choose-a-provider-and-transport)를 참고합니다.

API 클라이언트는 `/api/v1/model-providers`에서 계정을 생성합니다. 배포 환경의 설정, 인증 정보, 요청 설정 스키마는 `GET /api/v1/provider-types/model`로 조회합니다. API 키를 사용하는 유형은 대부분 `credential: {"api_key": "..."}`를 받으며 필요에 따라 `config.base_url`을 지정할 수 있습니다. 인증 정보 저장, 테스트, 교체 방법은 [공급자 관리](resources.md#providers)를 참고합니다.

다음 Chat Completions 공급자에는 업스트림 모델 ID 전체를 사용합니다. 계정에 별도 엔드포인트가 필요한 경우를 제외하고 기본 엔드포인트를 사용합니다.

| 공급자 유형 | 기본 엔드포인트                         | 카탈로그 채널  |
| ----------- | --------------------------------------- | -------------- |
| `fireworks` | `https://api.fireworks.ai/inference/v1` | `fireworks-ai` |
| `together`  | `https://api.together.xyz/v1`           | `togetherai`   |
| `cerebras`  | `https://api.cerebras.ai/v1`            | `cerebras`     |
| `sambanova` | `https://api.sambanova.ai/v1`           | `sambanova`    |
| `vercel`    | `https://ai-gateway.vercel.sh/v1`       | `vercel`       |
| `xai`       | `https://api.x.ai/v1`                   | `xai`, `x-ai`  |

예를 들어 Fireworks는 `accounts/fireworks/models/llama-v3p3-70b-instruct`, Together는 `meta-llama/Llama-3.3-70B-Instruct-Turbo` 같은 ID를 사용합니다. Vercel은 `anthropic/claude-sonnet-4.6` 같은 게이트웨이 ID를 사용합니다. 계정에서 사용할 수 있는 ID를 선택합니다. 이 엔드포인트는 HTTP Chat Completions용입니다. 이 API에서는 Responses나 xAI의 네이티브 서버 측 검색 도구를 사용할 수 없습니다. Grok Voice에는 `xai.realtime`을 사용합니다. Vercel을 제외한 모든 공급자에서 연결만 따로 테스트할 수 있습니다. Vercel의 공개 모델 목록으로는 인증 정보를 검증할 수 없으므로 모델 요청을 보내 접근 권한을 확인합니다.

**Google Vertex AI**에서는 접근 방식에 맞는 인증 정보를 선택합니다.

- **API 키:** API 키 방식의 게이트웨이나 Vertex Express Mode에 사용합니다. Project ID와 Location은 비워 둡니다. 게이트웨이를 사용한다면 Base URL에는 `/v1beta1`이나 모델 경로를 제외한 게이트웨이 오리진을 지정합니다. SDK는 `/v1beta1/publishers/google/models/...`로 `x-goog-api-key`를 보냅니다.
- **서비스 계정:** 중첩 구조가 없는 서비스 계정 인증 정보 객체와 필수 항목인 Project ID 및 Location을 입력합니다. 인증 정보 유형을 전환하면 이전에 양식에 입력한 내용이 지워집니다.

**Cloudflare AI Gateway**에서는 `account_id`에 32자 Cloudflare 계정 ID를 지정하고 API 토큰은 `api_key`로 저장합니다. 토큰에는 **Account → Workers AI → Read** 권한이 필요합니다. Cloudflare에서 기본 별칭에 사용할 BYOK 인증 정보나 통합 결제를 설정합니다. 특정 게이트웨이를 선택하려면 `gateway_id`를 지정합니다. 생략하면 기본 게이트웨이의 타사 모델을 사용합니다. `openai/gpt-5.4`나 `anthropic/claude-sonnet-4.6`처럼 전체 ID를 지정합니다. 두 모델 모두 `openai.chat_completions`를 사용합니다. 사용자 지정 `base_url`은 계정 정보에서 생성한 엔드포인트를 대체합니다. 이 URL은 `/ai`로 끝나야 하며 `/v1`, 메서드 경로, 쿼리, 프래그먼트를 포함할 수 없습니다. 이 연동은 연결만 확인하는 기능, 네이티브 서버 도구, 별도 Workers AI 카탈로그를 제공하지 않으므로 모델 요청을 보내 테스트합니다. [Cloudflare 통합 REST API](https://developers.cloudflare.com/ai-gateway/usage/rest-api/)를 참고합니다.

헤더를 기준으로 요청을 라우팅하거나 요금을 부과하는 게이트웨이라면 공급자에 **추가 요청 헤더**를 최대 32개까지 지정합니다. 값은 암호화되며 조회 시 `header_names`만 표시됩니다. 공급자 `PATCH` 요청에서 특정 헤더에 값을 지정하면 해당 값이 설정되고 `null`을 지정하면 삭제됩니다. 생략하면 기존 값이 유지됩니다. 전송, 인증, 프로토콜에 쓰이는 헤더 이름은 예약되어 있습니다. 시크릿은 암호화되는 이 헤더에 넣습니다. [요청별 헤더](models.md#advanced-request-settings)는 값을 읽을 수 있는 설정입니다.

## ChatGPT 구독 공급자

`openai_chatgpt`를 사용하면 워크스페이스 전체에서 ChatGPT 요금제를 사용할 수 있도록 권한을 부여하고 공급자 리소스에 권한 부여 정보를 저장할 수 있습니다.

1. **Workspace settings → Providers**에서 **ChatGPT** 공급자를 추가합니다. 기본 절차에서는 공개 OAuth 클라이언트를 동적으로 등록하므로 고정 인증 정보가 필요하지 않습니다.
2. **Continue with ChatGPT**를 선택하고 권한 부여 링크를 엽니다. 연결을 통해 모델을 호출할 수 있도록 로그인 과정에서 ChatGPT 요금제 사용에 동의합니다.
3. 브라우저 주소 표시줄의 콜백 URL 전체를 **Complete callback URL**에 복사한 뒤 **Complete sign-in**을 선택합니다. 루프백 페이지에 접속할 수 없어도 주소를 복사합니다. 이 URL은 다른 사람에게 공개하지 않습니다.
4. `openai.responses`와 계정의 모델 슬러그를 사용해 모델을 추가합니다. 계정에 표시되는 목록에서 선택하거나 ID를 직접 입력한 뒤 에이전트를 통해 테스트 메시지를 보냅니다.

Service는 원격에서도 실행할 수 있습니다. 붙여 넣은 콜백을 검증하고 인증 코드를 교환할 때 해당 URL을 직접 호출하지 않으며, 브라우저에서 서버의 루프백 리스너에 접속할 필요도 없습니다. 콜백 입력값이 잘못되었다면 수정한 뒤 재시도할 수 있습니다. 코드 교환이 시작된 후 로그인에 실패하면 권한 부여 절차를 새로 시작해야 합니다.

API로 연동하려면 다음 작업을 순서대로 수행합니다.

| 작업                  | `/api/v1/model-providers/{id}` 아래의 요청                               | 보관하거나 확인할 내용                                                                           |
| --------------------- | ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------ |
| 로그인 시작           | `POST /authorize`에 `{}` 전송                                            | `authorization_url`을 열고 `attempt_id`를 보관합니다.                                            |
| 로그인 완료           | `POST /authorization/callback`에 `attempt_id`와 전체 `callback_url` 전송 | 권한 부여 상태를 확인합니다.                                                                     |
| 상태 확인             | `GET /authorization`                                                     | 인증 정보가 제외된 상태와 계정 메타데이터를 확인합니다.                                          |
| 계정의 모델 목록 조회 | `GET /models`                                                            | 계정에 표시되는 `slug`와 `display_name`을 확인합니다. 실제 추론 권한은 요금제에 따라 달라집니다. |
| 연결 해제             | `DELETE /authorization`                                                  | 로컬 토큰이 삭제됩니다. 원격 접근 권한은 ChatGPT 설정에서 관리합니다.                            |

다시 로그인하면 등록 메타데이터를 재사용합니다. **Use another ChatGPT account**를 선택하거나 `POST /authorize`에 `{"new_registration": true}`를 보내면 저장된 계정 힌트를 사용하지 않습니다. 설정된 클라이언트가 없으면 새 클라이언트를 동적으로 등록하고, 명시적으로 설정한 클라이언트가 있으면 그대로 유지합니다. Codex 인증 정보로 이 권한 부여 절차를 대신할 수 없습니다.

이 공급자는 고정 엔드포인트를 사용하며 토큰과 진행 중인 권한 부여 정보를 공급자별로 암호화해 저장합니다. 요청에는 항상 `store: false`와 스트리밍을 사용합니다. 스트리밍을 사용하지 않는 호출자에게는 스트림을 수집한 결과를 반환합니다. Temperature, Top P, 출력 토큰 제한은 요청에서 제외합니다. 나머지 설정과 도구는 공식 ChatGPT 프로필을 따르므로 API 키로 호출하는 모델과 동작이 다를 수 있습니다.

### 셀프 호스팅 환경의 콜백

공개 클라이언트와 `http://127.0.0.1:<port>/auth/callback`을 사용합니다. 공급자 편집기의 **OAuth client ID**와 루프백 콜백 설정은 배포 기본값보다 우선합니다. 필드를 비워 두면 기본값을 상속합니다. 로그인을 다시 시작하기 전에 변경 사항을 저장합니다.

```sh
export A13N_PROVIDERS__CHATGPT_REDIRECT_URI="http://127.0.0.1:1456/auth/callback"
# Optional: reuse an issued public-client registration.
export A13N_PROVIDERS__CHATGPT_CLIENT_ID="issued-public-client"
```

기밀 클라이언트나 호스팅된 HTTPS 콜백을 사용하던 환경을 업그레이드한다면 기존 인증 정보를 지우고 공개 클라이언트의 루프백 인증 절차를 설정한 뒤 권한을 다시 부여합니다. 클라이언트 시크릿과 기존에 호스팅하던 콜백 경로는 지원하지 않습니다. 기존 공개 클라이언트 토큰은 계속 읽을 수 있습니다. 업그레이드 당시 진행 중이던 로그인은 다시 시작합니다. 클라이언트 ID를 변경하면 다른 클라이언트에 저장된 계정 힌트를 사용하지 않습니다.

공식 공급자가 토큰 만료와 401 응답에 따른 갱신을 처리합니다. Service는 새 인증 정보 전체를 저장하며 연결 해제나 교체 이후에 이전 상태를 저장하려는 요청은 거부합니다. 여러 워커가 같은 갱신 토큰을 동시에 사용하려 할 수 있습니다. 구독을 동시에 사용할 때는 갱신 실패를 모니터링하고 필요하면 권한을 다시 부여합니다. 로컬 연결을 해제한 뒤에도 활성 공급자에는 캐시된 토큰이 남을 수 있습니다. 추론, 토큰 갱신, 모델 검색에는 Service의 모델 전송 한도가 적용됩니다. 인증 코드 교환에는 고정 엔드포인트를 사용하는 공식 클라이언트를 사용합니다. 공통 연동 방식은 [모델 인증](../a13n-harness/model-authentication.md)을 참고합니다.

## Google AI Plan 구독 공급자

Google의 [Ultra 파일럿](https://aistudio.google.com/docs/google-ai-plan-in-other-apps)은 [목록에 있는 앱 7개](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)를 대상으로 2027년 1월 9일까지 진행됩니다. Agent Foundation은 이 목록에 없습니다. Google이 해당 배포 환경과 워크스페이스에서의 사용 목적을 승인한 경우에만 이 방식을 사용하고, 그 외에는 Gemini API 키를 사용합니다. Google FAQ에 따르면 목록에 없는 앱, 비공식 플러그인, 프록시는 대상에서 제외됩니다. [파일럿 참여 자격, 할당량, 참조 구현](../a13n-harness/model-authentication.md#google-ai-plan-subscription)을 참고합니다.

승인된 연동에는 `google_ai_plan` 모델 공급자를 생성합니다. **Google OAuth client**에 앱 등록 정보를 입력하거나, 배포 환경에 설정된 클라이언트 ID와 시크릿을 사용하려면 두 필드를 모두 비워 둡니다. 공급자 인증 정보는 암호화되며 `providers.google_ai_plan_client_id`와 `providers.google_ai_plan_client_secret` 또는 `A13N_GOOGLE_AI_PLAN_CLIENT_ID`와 `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`보다 우선합니다. 설정을 저장하고 참여 자격이 있는 개인 Ultra 계정으로 로그인한 뒤 루프백 URL 전체를 붙여 넣습니다. 클라이언트 ID와 시크릿을 교체하거나 지우면 기존 권한 연결이 해제됩니다. Google 정책에 따라 7일마다 다시 연결해야 하며 토큰 갱신 중 `invalid_grant` 또는 `invalid_dpop_proof` 오류가 발생한 뒤에도 다시 연결해야 합니다.

**Request headers**를 열어 **User-Agent**(`config.user_agent`)나 추가 헤더(`extra_headers`)를 설정합니다. 사용자 에이전트를 지정하지 않으면 `A13N_GOOGLE_AI_PLAN_USER_AGENT`, `agent-foundation/<version>` 순으로 적용합니다. Service는 추가 헤더 값을 공급자별로 암호화합니다. 이 설정은 `google.interactions`에만 적용되며 모델 기본값이나 개별 요청에서 재정의할 수 없습니다.

참여 대상인 모든 앱과 모델은 Antigravity와 별도로 제공되는 월간 할당량을 공유합니다. [무료 서비스 약관](https://aistudio.google.com/docs/terms#unpaid-services)이 적용되므로 Google은 프롬프트, 코드 컨텍스트, 도구 호출, 응답을 기록하고 제품과 모델 개선에 사용할 수 있습니다. 기밀 코드나 규제 대상 코드는 이 경로로 전송하지 않습니다. Google 검색 그라운딩에는 별도로 설정한 API 키가 필요합니다. Service는 유료 추론으로 자동 전환하지 않습니다.
