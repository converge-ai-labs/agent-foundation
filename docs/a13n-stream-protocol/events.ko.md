---
title: 이벤트와 처리기
description: 사용자 정의 이벤트 처리기와 구조화된 표시 상태를 활용해 Harness 실행의 AG-UI 이벤트를 변환하고 필터링하며 묶음 단위로 전달합니다.
---

[오프라인 빠른 시작](getting-started.md)이 동작하면 출력 코드를 애플리케이션의 전달 경로로 교체합니다. 공개 소스 항목을 순서대로 변환하고 반환된 이벤트 묶음을 직렬화한 뒤, 호스트를 통해 저장하거나 전송하세요.

## Harness 실행 관찰

아래 연동 코드는 `executable`, `input_value`, `bindings`와 호스트에서 구현한 `persist_and_publish()`가 있다고 가정합니다.

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
async with executable.stream(input_value, bindings=bindings) as run_stream:
    async for item in run_stream:
        new_events = observer.observe(item)
        await host.persist_and_publish(new_events)
```

`new_events`에는 현재 항목에서 생성된 이벤트만 들어 있습니다. 초기 콘텐츠가 있는 텍스트 조각은 시작 이벤트와 콘텐츠 이벤트를 모두 생성할 수 있습니다. 관찰 항목을 생략하면 빈 묶음이 반환될 수 있습니다. 새 묶음은 받는 대로 발행하세요.

독립적으로 실행하는 루트 실행이나 비동기 하위 실행마다 스트림 관찰자를 하나씩 만드세요. 관찰자는 첫 관찰에 성공했을 때 `thread_id`와 `run_id`를 고정하고, 전달받은 인라인 하위 실행은 각각 추적합니다. 소스가 단일 실행으로 한정된다면 `HarnessAguiObserver`를 사용할 수 있습니다.

인라인 하위 실행의 출력에는 원래 메시지와 도구 호출 ID가 그대로 유지되며 `subagentRunId`가 붙습니다. 이 값도 표시 상태의 키에 포함하세요. 하위 실행의 완료는 출력 변환과 상태 보존을 마친 후 채택된 위임 결과를 따르므로, 상위 실행 화면에도 Harness가 실제로 받아들인 결과가 표시됩니다.

### 이벤트 직렬화

관찰자는 타입이 지정된 AG-UI 모델을 반환합니다. JSON 호환 페이로드를 데이터베이스나 전송 계층에 전달하기 전에 전송 형식의 필드 별칭을 사용해 직렬화하세요.

```python
from ag_ui.core import Event
from pydantic import TypeAdapter

EVENT_ADAPTER = TypeAdapter(Event)

payloads = [
    EVENT_ADAPTER.dump_python(event, mode="json", by_alias=True)
    for event in new_events
]
```

영속 전달 ID와 커서는 이벤트를 감싼 호스트 엔벌로프에 보관하세요. 이렇게 하면 프로토콜의 소스 상관관계를 보존하면서 소비자가 안정적으로 이어 받을 수 있는 위치를 제공할 수 있습니다.

### 이벤트 매핑

메시지, 도구 호출, 실행 결과에는 표준 이벤트 타입을 사용합니다. CUSTOM 이벤트는 이벤트 이름과 페이로드에 따라 처리하세요.

| 소스 관찰 항목                    | AG-UI 출력                                                                                 |
| --------------------------------- | ------------------------------------------------------------------------------------------ |
| 논리적 실행 시작                  | `protocolVersion: "1.0"`이 포함된 `RUN_STARTED`                                            |
| 텍스트 시작, 내용, 종료           | `TEXT_MESSAGE_START`, `TEXT_MESSAGE_CONTENT`, `TEXT_MESSAGE_END`                           |
| 추론 콘텐츠와 서명                | 추론 메시지 이벤트와 `REASONING_ENCRYPTED_VALUE`                                           |
| 도구 호출 인수 전달 완료          | `TOOL_CALL_START`, `TOOL_CALL_ARGS`, `TOOL_CALL_END`                                       |
| 성공한 도구 호출의 결과           | `TOOL_CALL_RESULT`                                                                         |
| 완료, 취소, 일시 정지된 실행      | 해당 결과를 담은 `RUN_FINISHED`                                                            |
| 실패한 실행                       | `RUN_ERROR`                                                                                |
| 인라인 위임                       | `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR`                                  |
| 네이티브 `CapabilityEvent`        | 네이티브 `kind`를 사용하는 `CUSTOM`                                                        |
| 위 항목에 해당하지 않는 공개 관찰 | `a13n.harness.lifecycle`, `a13n.pydantic_ai.final_result`처럼 네임스페이스가 붙은 `CUSTOM` |

`TOOL_CALL_END`는 스트리밍으로 전달하는 입력 인수가 끝났음을 표시합니다. 실행 결과는 `TOOL_CALL_RESULT` 또는 종료 이벤트에서 확인합니다. 각 결과와 보류된 호출의 ID는 [종료 이벤트](api-reference.md#terminal-events)를 참고하세요.

### 콘텐츠와 대용량 사용자 정의 이벤트

사용자 정의 페이로드는 원래 의미를 보존합니다. 파일 편집은 변경 전후 데이터, 컨텍스트 압축은 요약 데이터, 셸 관찰은 상태를 담습니다. 관찰 종류에 맞게 각각 표시하세요. 압축 요약이 체크포인트 발행보다 먼저 도착할 수 있으므로, 호스트가 완료 결과를 받아 영속 저장한 뒤에만 체크포인트가 저장됐다고 표시하세요.

입력 관찰의 역할과 메시지 ID는 `value.event` 안에 들어 있으며 표시 메타데이터는 최상위에 있습니다. `display: false`는 일반 화면에서 숨깁니다. 도구 실행 결과에는 순서가 있는 텍스트·이미지·오디오·동영상·문서 조각이 포함될 수 있습니다. 공개 변환에서는 바이너리 페이로드를 생략하고 도구의 보조 미디어는 모델에만 전달합니다. [입력 메타데이터와 미디어](api-reference.md#input-metadata-and-media)를 참고하세요.

48 KiB보다 큰 CUSTOM 이벤트는 `a13n.stream.fragment` 프레임으로 나뉩니다. 구독마다 어셈블러 하나를 유지하고 직렬화한 CUSTOM 엔벌로프를 통째로 전달하세요.

```python
from a13n_stream_protocol import CustomEventAssembler

assembler = CustomEventAssembler()

# payload is a complete serialized CUSTOM event from this subscription.
complete = assembler.accept(payload)
if complete is not None:
    render_custom(complete["name"], complete["value"])
```

완성된 이벤트만 해석하세요. `assembler.gap`을 확인해 거부되거나 누락된 조각을 보고하고 새 구독 시작 시 어셈블러를 초기화합니다. 마지막 프레임의 누락은 호스트에서 전송 종료나 타임아웃으로 처리합니다. [이벤트 분할 예제](api-reference.md#fragment-a-complete-custom-event)에서 오프라인 왕복 테스트와 한도를 확인할 수 있습니다.

## 호스트 처리기 적용

호스트가 이벤트를 숨기거나 허용된 콘텐츠 필드를 수정해야 한다면 동기 처리기를 전달하세요. 다음 예제는 진단용 관찰 항목을 생략하고 텍스트 변경분 앞뒤의 널 문자를 제거합니다.

```python
from typing import Any

from ag_ui.core import Event
from ag_ui.core.events import CustomEvent, TextMessageContentEvent
from a13n_harness import HarnessStreamEvent
from a13n_stream_protocol import HarnessAguiStreamObserver


def process_event(
    source: HarnessStreamEvent[Any],
    event: Event,
) -> Event | None:
    del source
    if isinstance(event, CustomEvent) and event.name == "a13n.harness.diagnostic":
        return None
    if isinstance(event, TextMessageContentEvent):
        return event.model_copy(update={"delta": event.delta.strip("\x00")})
    return event


observer = HarnessAguiStreamObserver(processor=process_event, retain_events=False)
```

관찰자는 이벤트를 분할하기 전에 처리기를 적용하고 교체한 모든 이벤트를 검증합니다. 이벤트 ID, 상관관계, 구조는 유지하세요. 수정 가능한 필드는 [교체 규칙 표](api-reference.md#processor-replacement-limits)에 있습니다. CUSTOM 콘텐츠를 숨기려면 이벤트 전체를 생략합니다.

처리기는 입력과 고정된 호스트 설정에만 의존하는 순수 함수로 구현하세요. 같은 소스를 재생하면 같은 이벤트가 나와야 합니다. 저장과 발행은 `observe()`가 반환된 후 처리기 바깥에서 수행합니다. 이렇게 하면 교체 이벤트가 잘못됐을 때 현재 소스 항목의 일부만 반영되는 일을 막을 수 있습니다.

## 누적 스냅샷 읽기

디버깅하거나 같은 프로세스에서 확인할 때는 기본값인 `retain_events=True`로 관찰자를 생성합니다. 현재 이벤트 수를 기록한 뒤, 그 시점까지의 이벤트를 묶음 단위로 읽습니다.

```python
stop = observer.event_count
for start in range(0, stop, 100):
    events = observer.snapshot(start=start, stop=min(start + 100, stop))
    inspect_batch(events)
```

반환된 이벤트는 내부 상태와 분리된 복사본입니다. 복사본을 변경해도 관찰자에는 영향이 없습니다. 메모리의 저널은 크기 제한 없이 증가하며 인덱스는 0부터 시작하는 로컬 목록 위치입니다. 전송 재연결용 커서는 호스트의 전송 엔벌로프에서 관리하세요.

`retain_events=False`일 때도 `observe()`는 같은 변환 이벤트를 반환하지만 `event_count`는 0을 유지하고 `snapshot()`은 `AguiObservationError`를 발생시킵니다. 토큰 이벤트를 모두 보관하지 않고도 누적된 표시 콘텐츠가 필요하면 [DisplayFold 체크포인트](replay.md#restore-a-compact-display-checkpoint)를 사용하세요.
