---
title: Live 대화
description: Harness에서 양방향 음성·텍스트 대화를 실시간으로 실행하고, 대화 중 도구 호출과 승인을 처리하며, 상태를 저장해 이어갑니다.
---

Live 실행은 사용자가 말하고 모델이 응답하며 도구가 실행되는 동안 양방향 세션을 유지합니다. 디바이스 오디오 캡처와 재생은 애플리케이션이 담당하고, 에이전트의 도구, 권한, 컨텍스트, 플러그인, 이식 가능한 상태는 Harness가 제공합니다.

| 연동 방식                                          | API                        | 애플리케이션의 역할                            |
| -------------------------------------------------- | -------------------------- | ---------------------------------------------- |
| 네이티브 실시간 모델에서 Harness 도구 호출         | `ExecutableAgent.live()`   | 모델과 음성·텍스트 입력, 재생기를 제공합니다.  |
| 구독 음성을 호스트가 관리하는 에이전트 작업에 연결 | `CodexLiveModel.connect()` | WebRTC 피어를 제공하고 위임 작업을 수락합니다. |

이미 브라우저에서 사용할 수 있는 마이크 UI는 [Harness UI Live 모드](../a13n-harness-ui/live-mode.md)를 참고하세요.

## Live 실행 열기

오디오 디바이스를 연결하기 전에 먼저 텍스트를 한 번 주고받아 연결 생명주기와 상태 내보내기를 확인하세요. `OPENAI_API_KEY`와 `OPENAI_REALTIME_MODEL`을 설정하고 `live_demo.py`를 저장한 뒤 `uv run --locked python live_demo.py`를 실행합니다.

```python
import asyncio
import os

from a13n_harness import (
    AgentDefinition, AgentSpec, HarnessBuilder, HarnessEvent,
    HarnessRunResultEvent, HarnessState,
)
from pydantic_ai.messages import PartEndEvent, RealtimeTurnCompleteEvent, SpeechPart
from pydantic_ai.realtime.openai import OpenAIRealtimeModel


async def exchange(agent, model, prompt, previous_state=None):
    async with asyncio.timeout(60), agent.live(
        model=model, previous_state=previous_state,
    ) as live:
        await live.send(prompt, respond=True)
        async for item in live:
            if isinstance(item, HarnessEvent):
                event = item.event
                if isinstance(event, PartEndEvent) and isinstance(event.part, SpeechPart):
                    print(event.part.transcript or "")
                if isinstance(event, RealtimeTurnCompleteEvent):
                    await live.close()
            elif isinstance(item, HarnessRunResultEvent):
                assert item.result.status == "completed", item.result.failure
                assert item.result.output is None
        return await live.export_state()


async def main():
    agent = HarnessBuilder().build(
        AgentDefinition(output_type=str, agent=AgentSpec(instructions="Answer briefly."))
    )
    model = OpenAIRealtimeModel(os.environ["OPENAI_REALTIME_MODEL"])
    state = await exchange(agent, model, "Say hello.")
    restored = HarnessState.model_validate_json(state.model_dump_json())
    print(restored.thread_id)


if __name__ == "__main__":
    asyncio.run(main())
```

`live()`에는 네이티브 `RealtimeModel`을 명시적으로 전달합니다. Live 실행마다 컨텍스트와 실행 환경 핸들을 새로 바인딩합니다. `uv run --locked python dev/harness/live_smoke.py --model YOUR_REALTIME_MODEL`로 도구 호출과 오디오 스트림 소비를 확인할 수도 있습니다.

## 오디오 전송과 끼어들기 처리

양방향 음성 대화에서는 다음 세 작업을 동시에 실행합니다.

1. 모델 오디오 프로필에 맞는 PCM 조각을 `live.send_audio(bytes_or_async_iterable)`에 공급합니다.
2. `async for item in live`로 전사, 도구 이벤트, 종료 `HarnessRunResultEvent`를 순회합니다.
3. `live.stream_audio()`를 끝까지 소비해 오디오 재생기에 전달합니다. 의미 이벤트에는 원본 음성 바이트가 들어 있지 않습니다. `audio_retention`의 기본값은 `"transcript_only"`이며 내보내는 기록에는 `"input_audio"`, `"output_audio"`, `"all"`도 사용할 수 있습니다.

지원되는 모델에서 턴 경계를 직접 제어하려면 `commit_audio()`, `clear_audio()`, `create_response()`를 호출합니다. 사용자가 끼어들면 로컬 재생을 중지하고 아래 호출 중 하나를 선택하세요.

| 호출                          | 동작                                                                               |
| ----------------------------- | ---------------------------------------------------------------------------------- |
| `interrupt(played_ms=...)`    | 밀리초 단위의 실제 재생 위치에서 자릅니다.                                         |
| `interrupt(played_bytes=...)` | 재생한 누적 PCM 바이트 위치에서 자릅니다. `stream_audio` 소비자가 하나여야 합니다. |
| `interrupt()`                 | 재생 위치에서 자르지 않고 현재 생성을 취소합니다.                                  |

## 도구, 인라인 승인, 실행 재개와 사용량

연결을 열면 네이티브 도구 스키마가 모델에 전달됩니다. 음성 소켓을 유지하면서 민감한 호출을 승인하거나 외부 도구 결과를 전달하려면 에이전트 Capability 또는 `RunBindings`에 `HandleDeferredToolCalls`를 등록하세요. 활성 연결 안에서 보류 호출을 처리할 수 있습니다. Harness는 초기 컨텍스트를 세션 지시에 반영하고 도구 호출이 끝날 때 갱신한 컨텍스트를 추가합니다.

실시간 도구 갱신을 지원하는 모델에서는 `load_capability`로 세션 도중 보류된 도구를 추가할 수 있습니다. 호출 결과에는 갱신한 컨텍스트도 포함됩니다. 도구 세트가 고정된 모델은 도구를 제공하는 지연 로드 Capability가 연결 시작 시점까지 로드되지 않았으면 거부합니다.

정상 종료는 `close()`, 중단은 `cancel()`을 호출합니다. 마지막 `HarnessRunResultEvent`까지 순회한 뒤 `await live.export_state()`로 내보낸 상태를 저장하세요. 음성은 메시지에 들어 있으므로 `result.output`은 항상 `None`입니다. 새 연결에서 스레드를 이어가려면 `agent.live(...)`에 `previous_state=restored`를 전달하세요.

사용량을 집계할 때는 `live.usage` 또는 최종 `UsageSnapshot`을 읽습니다. `model_usage_coverage="responses_only"`이므로 세션 단위의 전사나 지속 시간 비용은 포함하지 않습니다. 원시 진단 데이터가 필요할 때만 `live.native_usage`를 확인하세요. Live 모드에서 `RunBindings.model_call_check`는 `live_model_check_unsupported`로 거부됩니다.

## Codex 음성 연결

구독 음성에서 호스트의 기존 에이전트 워크플로로 작업을 위임하려면 `CodexLiveModel`(`a13n_harness.models.codex_live`)을 사용합니다.

1. `OpenAICodexCredentialSource`([모델 인증](model-authentication.md))와 선택적 `CodexLiveVoice`(기본값 `"cove"`)를 사용해 `CodexLiveModel`을 생성합니다.
2. 미디어 피어에서 WebRTC 오퍼를 만들고 `async with model.connect(offer_sdp, instructions=..., on_answer=..., initial_items=...) as session:`으로 진입합니다. `on_answer`에서 `answer_sdp`를 적용하고 피어 연결이 성립한 뒤 반환합니다.
3. `session.events()`를 소비하면서 `SessionReady`, `Transcript(role, text, final)`, `Delegation(item_id, text, context)`를 각각 처리합니다.
4. 사용자에게 보여 줄 결과는 `await session.append_speech(text, delegation_id=...)`, 진행 상황은 `await session.append_status(...)`로 돌려보냅니다. 비공개 추론은 전송하지 마세요.
