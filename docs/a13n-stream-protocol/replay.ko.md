---
title: 재생과 복구
description: 스트리밍 도중 가벼운 표시 체크포인트를 내보내고, 클라이언트 재연결 후 AG-UI 프런트엔드 상태를 결정적으로 재생하거나 복원하는 방법을 설명합니다.
---

스트림 소비자가 응답 도중 다시 시작되면 체크포인트로 작성 중이던 메시지를 중단 위치에서 이어 받을 수 있습니다. 같은 위치의 표시 콘텐츠와 파서 상태를 함께 저장한 뒤, 누락 없는 나머지 구간을 공급합니다. 아래 예제는 화면 표시 상태 복원과 소스 기록 재생을 보여 주고, 이 두 복구 경로와 에이전트 실행 복구의 관계를 설명합니다.

## 복구 경로 선택

호스트에 저장한 데이터에 맞는 경로를 선택하세요.

| 저장한 데이터                                       | API                                                              | 결과                                            |
| --------------------------------------------------- | ---------------------------------------------------------------- | ----------------------------------------------- |
| 표시 항목 및 재개 상태                              | `DisplayFold.restore(snapshot)`                                  | 메시지와 도구 호출, 파서 상태를 복원합니다.     |
| 관찰자 재개 상태                                    | `HarnessAguiStreamObserver.restore(continuation, processor=...)` | 같은 루트 스트림의 변환을 이어갑니다.           |
| 빠짐없이 순서대로 저장한 유한한 Harness 소스 앞부분 | `await observer.resume(history)`                                 | 소스 관찰 항목을 재생해 변환 상태를 구성합니다. |
| `HarnessState`                                      | 새 Harness 실행 시작                                             | 에이전트 실행을 이어갑니다.                     |

체크포인트와 후속 구간을 선택할 때 사용할 호스트 위치를 함께 저장하세요. 해당 위치 바로 다음부터 중복이나 공백 없이 재개합니다. 상태를 재구성할 때는 같은 Harness·Stream Protocol 릴리스와 처리기 정책을 사용하세요.

## 가벼운 표시 체크포인트 복원

다음 예제 전체를 [빠른 시작 환경](getting-started.md)에서 실행하세요. `Hello` 직후 메시지 처리를 멈추고 체크포인트를 직렬화한 다음, ` world`를 받기 전에 복원합니다.

```python
from a13n_stream_protocol.display import DisplayFold, DisplaySnapshot

prefix = [
    {"type": "TEXT_MESSAGE_START", "messageId": "message-1", "role": "assistant", "timestamp": 1000},
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": "Hello", "timestamp": 1001},
]
suffix = [
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": " world", "timestamp": 1002},
    {"type": "TEXT_MESSAGE_END", "messageId": "message-1", "timestamp": 1003},
]
fold = DisplayFold("run-example")
fold.fold(prefix)
checkpoint_json = fold.export().model_dump_json()

restored = DisplayFold.restore(DisplaySnapshot.model_validate_json(checkpoint_json))
restored.fold(suffix)

uninterrupted = DisplayFold("run-example")
uninterrupted.fold(prefix + suffix)
assert restored.export() == uninterrupted.export()
item = next(iter(restored.items.values()))
assert item.content["text"] == "Hello world"
assert item.state == "completed"
```

단언문은 복원한 전체 스냅샷과 마지막 텍스트, 완료 상태를 검증합니다. `export()`는 내부 상태와 분리된 복사본을 반환하고 진행 중인 메시지와 도구 호출은 열린 상태로 유지합니다. 호스트에서는 `checkpoint_json`과 해당 전달 위치를 함께 영속 저장하세요. 처리기를 사용하는 누적 객체를 만들거나 복원할 때는 같은 `processor=`를 제공하세요.

네이티브 Harness 스트림은 누적 객체의 내장 변환기로 처리할 수 있습니다. 아래 연동 코드는 `run_id`, `run_stream`과 호스트의 저장·전달 메서드가 있다고 가정합니다.

```python
fold = DisplayFold(run_id)
async for source in run_stream:
    observed = fold.fold(fold.events(source), source)
    await host.persist_and_publish(observed)
```

`source`를 전달하면 변환 이벤트의 정규화와 함께 실패한 도구 결과도 표시할 수 있습니다. 소스 항목 하나를 처리한 뒤에 내보내세요. 체크포인트에 네이티브 변환 상태가 들어 있으므로, 복원한 누적 객체에 같은 루프로 다음 소스 항목을 공급할 수 있습니다.

전체 내보내기의 비용이 커지면 `capture_delta()`를 사용하세요.

1. 이전에 캡처한 항목을 보관합니다.
2. 새로 캡처한 변경분을 항목 ID로 병합합니다. 항목을 정정해도 기존 ID는 유지됩니다.
3. 병합한 항목을 새 캡처의 재개 상태 및 해당 호스트 위치와 함께 저장합니다.

변경분에는 바뀐 항목만 들어 있으므로 전체 체크포인트를 만들려면 이전 구간이 필요합니다. 체크포인트 캡처와 실시간 전달 위치 추적은 별개입니다. 페이징할 때는 더 이상 바뀌지 않는 항목만 활성 목록에서 제외하고 다음 순번을 유지합니다. 표시 타입과 콘텐츠 한도는 [API 레퍼런스](api-reference.md#display-apis)를 참고하세요.

## 소스 기록에서 재개

호스트에 Harness 관찰 원본이 있다면 소스를 재생하세요. 새 관찰자를 만들고 유한한 앞부분을 재생해 상태를 복원한 뒤, 다음 소스 항목부터 처리합니다. 예제의 `source_journal`, `cursor`, `host`는 애플리케이션이 관리합니다.

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
await observer.resume(source_journal.read_prefix(run_id=run_id, through=cursor))

async for item in source_journal.tail(run_id=run_id, after=cursor):
    await host.persist_and_publish(observer.observe(item))
```

`resume()`은 비동기 이터러블을 소비하고 `None`을 반환합니다. 과거 이벤트를 발행하지 않고 상태만 재구성합니다. `retain_events=True`로 설정하면 과거 이벤트도 `snapshot()`에서 확인할 수 있습니다. 이 예제에서는 별도의 저널을 두지 않습니다.

### 호스트가 보장해야 할 사항

루트 스트림 하나와 그 인라인 하위 실행의 정확한 앞부분을 원래 순서대로 제공하고, 공개 Harness 소스 항목으로 디코딩하세요. `observer.resume()`은 Harness 소스 항목을 받으며, 직렬화된 AG-UI 이벤트 레코드는 `DisplayFold.fold()`에 전달합니다.

재생 구간의 끝과 실시간 후속 구간의 시작은 같은 호스트 커서로 선택하세요. 변환에 앞서 전달 중복을 제거하고 누락을 감지합니다. 재생이 끝난 후 실시간 관찰 항목을 공급하세요. 관찰자 하나에는 호출을 순차적으로 전달합니다.

`observer.export()`의 결과가 있다면 `HarnessAguiStreamObserver.restore(saved, processor=process_event)`로 바로 복원할 수 있습니다. 복원된 관찰자는 이벤트를 보관하지 않습니다. 실행 가능한 콜백은 재개 상태에 저장되지 않으므로 처리기를 다시 지정합니다.

### 실패와 재시도

`resume()`이 실패하거나 취소되면 관찰자는 초기 상태에 머뭅니다. 기록 소스를 수정하고 앞부분 전체로 다시 시도하세요. 관찰 또는 재생에 성공했다면 `observe()`로 이어갑니다. 이 관찰자에서 다시 `resume()`을 호출하면 거부됩니다.

## 관찰자 재개와 에이전트 복구

모델이나 도구의 실행을 이어가려면 [Harness 상태와 재개](../a13n-harness/state-and-resume.md)를 사용하세요. 이 방식은 새 관찰자와 함께 새 실행을 시작하므로 이전 실행의 표시 상태는 별도로 보관합니다. 호스트가 시작하는 압축 실행에도 같은 경계가 적용됩니다. 해당 실행의 체크포인트와 화면에 표시할 요약 상태는 각각 별도로 저장합니다.

## 오류와 원자성

`AguiObservationError`는 잘못된 상관관계, 재생 사용 방식 또는 처리기의 이벤트 교체를 나타냅니다. `TypeError`는 Python 입력 타입이 잘못됐다는 뜻입니다. `observe()`가 실패하면 해당 소스 항목은 관찰자에 반영되지 않으므로, 호스트에서 원인을 수정하고 변환을 다시 시도할 수 있습니다.

변환에 성공한 뒤의 저장과 전달은 호스트의 트랜잭션 규약을 따릅니다. 이 단계에서 실패해도 관찰자의 변환 상태는 이미 진행됐습니다. 각 소스 항목을 한 번만 관찰하도록 보관 중인 출력 묶음이나 저장된 체크포인트와 후속 구간에서 전달을 복구하세요.
