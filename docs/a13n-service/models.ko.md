---
title: 모델
description: Service에 LLM 공급자를 연결하고, 워크스페이스 모델을 등록하고, 추론과 컨텍스트의 기본값 및 사용자 지정 토큰 요금을 설정하고, 미디어 분석을 활성화합니다.
---

먼저 업스트림 인증 정보로 [모델 공급자를 연결](model-providers.md#model-providers)한 다음 워크스페이스 **모델**을 등록합니다. 에이전트는 변경할 수 없는 `key`로 모델을 참조합니다.

## 모델 추가하기

Console에서 **Models → Add model**을 열고 공급자를 고릅니다. 카탈로그에서 모델을 선택하거나 업스트림 모델 ID를 직접 입력한 뒤 모델의 기능, 설정, 요금을 확인하고 저장합니다.

API로 추가할 때는 `POST /api/v1/models`를 사용합니다. 워크스페이스와 공급자에 대한 `write` 권한이 필요합니다.

```json
{
  "provider_id": "mprov_...",
  "key": "local-llama",
  "name": "Llama (local)",
  "config": {
    "model_name": "llama3.3",
    "model_api": "ollama.chat_completions",
    "characteristics": {"context_window_tokens": 131072},
    "settings": {"max_tokens": 4096}
  }
}
```

- `GET /api/v1/model-catalog?provider=openai&model=gpt-5.5`로 공개 메타데이터를 조회해 `characteristics`, `pricing`, `catalog_ref`를 미리 채울 수 있습니다.
- 모델을 갱신하려면 `PATCH /api/v1/models/{key}`와 `If-Match`를 사용합니다. `config`를 보내면 객체 전체가 교체됩니다. 모델을 비활성화하려면 `{"enabled": false}`를 전송합니다.
- `config.characteristics`에 모델이 직접 처리할 수 있는 바이너리 입력(`image_understanding`, `video_understanding`, `audio_understanding`, `document_understanding`)을 선언하고 필요에 따라 `image_input` 한도([공통 이미지 정책](../a13n-harness/models.md#image-input-policy))를 지정합니다.

음성 기능을 사용하려면 모델을 등록할 때 [실시간 모델 API](model-providers.md#model-providers)를 선택한 다음, [실시간 통화](realtime.md)에서 사용할 에이전트의 기본 모델로 지정합니다. 일반 텍스트 실행에는 비실시간 모델을 사용합니다. 실시간 이미지 지원 여부는 실시간 모델 프로필을 기반으로 결정되며, 사용 가능 여부를 조회한 응답에서 확인할 수 있습니다.

### 고급 요청 설정

모델 전체에 적용할 기본값은 `config.settings`에서, 에이전트별 재정의는 `agent.config.model_settings`에서 지정합니다. 예를 들어 `openai_reasoning_effort`, `max_tokens`, `temperature`, `cache: "12h"`, `openai_store: false`, `extra_headers`, `extra_body`를 설정할 수 있습니다.

설정은 Service 기본값 → 모델 `config.settings` → 에이전트 `model_settings` 순서로 적용되며 뒤에 오는 설정이 우선합니다. 실행 단위로 `model_settings`를 지정하면 모델 기본값은 유지되며 에이전트의 `model_settings` 객체 전체가 교체됩니다.

Service는 이 기능을 지원하는 요청형 모델에 프롬프트 자동 캐싱을 기본적으로 적용합니다. Anthropic과 OpenAI의 캐시 보존 기간을 각각 지정하려면 Service TOML 설정에 다음을 추가합니다.

```toml
[providers.auto_prompt_cache]
anthropic = "5m"
openai = "12h"
```

`A13N_PROVIDERS__AUTO_PROMPT_CACHE='{"anthropic":"5m","openai":"12h"}'`로 동일한 정책을 설정할 수도 있습니다. Anthropic 설정은 Anthropic Messages와 OpenRouter 및 Bedrock에서 Anthropic을 업스트림으로 사용하는 모델에 적용됩니다. OpenAI 설정은 Responses와 Chat Completions에 적용되며, 두 API를 사용하는 Azure 모델도 포함됩니다. 값을 생략한 항목에는 `default`가 적용되며, `default`도 생략하면 `true`가 적용됩니다. 전체적으로 캐시 기본값을 자동 적용하지 않으려면 `[providers]`에서 `auto_prompt_cache = false`를 지정합니다. 모델과 에이전트에 명시적으로 지정한 설정은 그대로 적용됩니다. 설정할 수 있는 값은 [설정 레퍼런스](configuration-reference.md#providers)를 참조합니다.

호환되는 비실시간 게이트웨이를 통해 프롬프트 캐시 라우팅을 사용하려면 모델 공급자에 `config.session_affinity_header`를 설정합니다.

## 미디어 분석

사용 중인 에이전트의 기본 모델이 이미지, 오디오 또는 동영상을 직접 처리하지 못할 때는 워크스페이스의 비실시간 대체 모델을 설정합니다. Console에서 **Workspace settings → Media understanding**을 사용하거나, `GET`으로 조회한 뒤 `If-Match`와 `{"image": "model-key", "video": null, "audio": null}`을 포함해 `PUT /api/v1/media-understanding-defaults`를 호출합니다. 에이전트에서 `media_understanding`을 명시적으로 지정하면 워크스페이스 기본값보다 우선합니다.

## 사용량 및 요금

Service는 컨텍스트 압축, 도구 위험 검토, 미디어 분석, 서브에이전트를 포함한 모든 호출을 선택한 워크스페이스 모델의 `key`로 집계합니다. 해당 모델에 저장된 `pricing`은 호출 당시의 값으로 [사용량 기록](inspect-runs.md#usage)에 남깁니다.

## 모델 공급자

<span id="chatgpt-subscription-provider"></span> <span id="self-hosted-callback"></span>

- [모델 공급자 레퍼런스](model-providers.md)
