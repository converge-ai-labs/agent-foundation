---
title: 멀티미디어 이해
description: Harness에서 모델의 네이티브 멀티모달 입력이나 미디어 분석 전용 에이전트로 이미지, 오디오, 동영상, 미디어 URL을 분석합니다.
---

에이전트는 워크스페이스 미디어 파일을 `view(file_path, instructions=...)`로 분석하고, 미디어가 바로 내려오는 HTTP(S) 주소는 `read_media_url(url, instructions=None, media_type=None)`로 분석합니다.

| 설정                                               | 전달 경로                                               |
| -------------------------------------------------- | ------------------------------------------------------- |
| `AgentSpec.model_characteristics`에 입력 유형 선언 | 원본 바이트를 `BinaryContent`로 모델에 직접 전달합니다. |
| 입력 유형은 선언하지 않고 폴백 제공자를 설정       | 전용 폴백 모델 또는 사용자 정의 제공자가 분석합니다.    |
| 둘 다 설정하지 않음                                | `media_understanding_unavailable`을 반환합니다.         |

## 모델의 네이티브 지원 유형 선언

현재 모델과 전송 계층이 네이티브로 지원하는 바이너리 입력 유형만 선언하세요.

```python
from a13n_harness import AgentSpec, HarnessModelCharacteristics, ModelCapability

agent_spec = AgentSpec(
    model="google-cloud:gemini-3.5-flash",
    model_characteristics=HarnessModelCharacteristics(
        capabilities=frozenset({
            ModelCapability.IMAGE_UNDERSTANDING,
            ModelCapability.VIDEO_UNDERSTANDING,
            ModelCapability.AUDIO_UNDERSTANDING,
        })
    ),
)
```

## 미디어 분석 폴백 모델 설정

기본 모델이 텍스트 전용이거나 특정 미디어 유형을 지원하지 않으면 환경 변수 또는 실행별 `RunBindings`로 폴백 모델을 공급합니다.

| 유형   | 모델 경로 환경 변수                      | 선택적 `ModelSettings` JSON 환경 변수             |
| ------ | ---------------------------------------- | ------------------------------------------------- |
| 이미지 | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL` | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL_SETTINGS` |
| 동영상 | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL` | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL_SETTINGS` |
| 오디오 | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL` | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL_SETTINGS` |

또는 선택을 마친 모델을 `RunBindings`에 바인딩하세요. `supports(kind)`와 `async understand(request, *, usage=None)`를 구현한 사용자 정의 제공자도 바인딩할 수 있습니다.

```python
from a13n_harness import RunBindings
from a13n_harness.toolsets import AgentMediaUnderstandingProvider

provider = AgentMediaUnderstandingProvider(
    models={"audio": audio_model, "image": image_model},
    model_ids={"audio": "audio-default", "image": "image-default"},
    model_settings={"audio": {"temperature": 0.1}},
)
bindings = RunBindings.embedded(file_media_understanding=provider)
```

## 한도 및 사용량 기록

- **한도:** 이미지는 최대 100 MiB(준비한 이미지 또는 조각당 기본 base64 한도는 5 MiB), 오디오와 동영상은 최대 16 MiB입니다. `read_media_url`은 최초 URL과 최대 5회 리디렉션에서 `RunConfiguration.allowed_hosts`를 확인합니다.
- **사용량과 권한:** 보조 호출의 사용량은 `files.media_understanding`(`filesystem.view`)과 `media.url_understanding`(권한 ID `media.read_video_url`)에 기록됩니다.
