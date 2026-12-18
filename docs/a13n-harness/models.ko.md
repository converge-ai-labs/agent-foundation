---
title: 모델
description: Harness에서 모델 라우팅, 실행별 동적 모델 리졸버, 컨텍스트 예산, 이미지 입력 정책, 게이트웨이 세션 선호도를 설정합니다.
---

애플리케이션의 책임 범위에 맞춰 Harness의 모델 선택 방식을 결정하세요.

| 필요한 기능                                                   | 설정                                                                      |
| ------------------------------------------------------------- | ------------------------------------------------------------------------- |
| 고정 제공자 경로                                              | `AgentSpec(model="openai-responses:gpt-5")`                               |
| 구체적인 네이티브 클라이언트 또는 오프라인 `TestModel`        | `HarnessBuilder().build(..., model=native_model)`(`AgentSpec.model=None`) |
| 실행별 테넌트·계정·OAuth 자격 증명 선택                       | `AgentSpec.model`의 논리적 문자열과 새 `RunBindings.model_resolver`       |
| 에이전트 그래프 전체가 공유하는 사용자 정의 게이트웨이 팩터리 | `HarnessBuilder(gateway_provider_factory=...)`와 `gateway@provider:model` |

## 모델 선택

이식 가능한 `HarnessState`에 자격 증명이 들어가지 않도록 `AgentSpec.model`에는 논리적 ID를 지정하고, 실행마다 네이티브 Pydantic AI `Model`을 결정합니다.

```python title="models_demo.py"
import asyncio
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from pydantic_ai.models.function import FunctionModel


async def respond(messages, info):
    yield "Route selected"


async def resolve(context, model_id):
    assert model_id == "logical:support"
    return FunctionModel(stream_function=respond)


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(model="logical:support"), output_type=str
    )
    result = await executable.run(
        "First question", bindings=RunBindings.embedded(model_resolver=resolve)
    )
    print(result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

네이티브 모델을 동기적으로 만들거나 패치할 때는 `infer_model("openai-responses:gpt-5", provider_factory=..., patches=...)`를 사용합니다. 공식 모델의 컨텍스트 특성은 `a13n_harness.model_catalog`의 `get_official_model_catalog()`로 조회하세요.

## 모델 특성과 설정 별칭

로컬 컨텍스트 예산은 `AgentSpec.model_characteristics`(`HarnessModelCharacteristics`), 제공자 요청 매개변수는 `AgentSpec.model_settings`로 설정합니다. 이름이 있는 프리셋은 `resolve_model_characteristics`와 `resolve_model_settings`로 해석할 수 있습니다.

```python
from a13n_harness import AgentSpec, HarnessModelCharacteristics
from a13n_harness.models import resolve_model_characteristics, resolve_model_settings
from pydantic_ai.settings import ModelSettings

model = "anthropic:claude-sonnet-5"
spec = AgentSpec(
    model=model,
    model_characteristics=resolve_model_characteristics(
        model,
        aliases=("anthropic:context-1m",),  # context-200k | context-400k | context-1m
        overrides=HarnessModelCharacteristics(compact_threshold=0.85),
    ),
    model_settings=resolve_model_settings(
        model,
        aliases=("anthropic:interleaved-thinking", "anthropic:max-output-128k"),
        overrides=ModelSettings(temperature=0.2),
    ),
)
```

### 이미지 입력 정책

`HarnessModelCharacteristics.image_input`에 `ImageInputPolicy`를 지정합니다. 요청 시 이미지 준비를 끄려면 `None`으로 설정하세요([필터](context.md#filters) 참고).

| 필드                                                                   | 기본값                | 의미                                                                          |
| ---------------------------------------------------------------------- | --------------------- | ----------------------------------------------------------------------------- |
| `support_gif`                                                          | `true`                | 바이너리 GIF를 허용합니다. `false`는 설명 텍스트로 대체합니다.                |
| `max_images` / `image_retention_ratio`                                 | `20` / `0.6`          | 요청당 최대 이미지 수와 한도 초과 시 유지할 비율입니다.                       |
| `max_image_bytes` / `max_image_dimension`                              | `5242880` / `8000`    | 이미지별 base64 바이트 한도(5 MiB)와 가로·세로 중 한 축의 최대 픽셀 수입니다. |
| `split_large_images` (`image_split_max_height`, `image_split_overlap`) | `true` (`4096`, `50`) | 높이가 큰 이미지를 압축하기 전에 분할합니다.                                  |

## 모델 요청 선호도

게이트웨이 세션 헤더와 `openai_prompt_cache_key` 자동 삽입을 설정합니다. 자동 삽입은 `gpt-<digit>*` 및 `openai/gpt-<digit>*` 모델에서 기본 활성화되며 `A13N_HARNESS_MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED`로 전환할 수 있습니다.

```python
from a13n_harness import HarnessBuilder

builder = HarnessBuilder(
    session_affinity_header="x-litellm-session-id",
    openai_prompt_cache_key_enabled=True,
)
```

Harness는 `thread_id`에서 결정적으로 도출한 UUID v5로 두 값을 채웁니다(`a13n_harness.model_affinity`의 `derive_model_affinity_id`).

## 아웃바운드 HTTP 프록시

`create_model_http_client()`로 구성한 경로는 `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`를 따릅니다. CIDR 블록과 도메인 접미사도 지원합니다.

## 아웃바운드 TLS 검증

직접 관리하는 HTTP 클라이언트는 기본적으로 인증서와 호스트 이름을 검증합니다. 로컬에서 트래픽 가로채기를 디버깅할 때만 호스트 프로세스를 시작하기 전에 환경에 `A13N_OUTBOUND_TLS_VERIFY=false`를 설정하세요.
