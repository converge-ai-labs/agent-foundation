---
title: 공개 API 및 페이로드 레퍼런스
sidebarTitle: API 및 페이로드 레퍼런스
description: Stream Protocol의 관찰자, 표시 체크포인트 프로젝터, 사용자 정의 AG-UI 이벤트 스키마, 처리기가 값을 바꿀 수 있는 규칙을 설명합니다.
---

소비자를 구현할 때 참고하세요. 바로 실행할 수 있는 예제는 [빠른 시작](getting-started.md)에 있습니다. 연동 순서와 체크포인트 처리 방법은 [이벤트와 처리기](events.md), [재생과 복구](replay.md)를 참고하세요.

## 공개 API 이름

다음 이름을 `a13n_stream_protocol`에서 가져옵니다.

| 이름                         | 용도                                                                               |
| ---------------------------- | ---------------------------------------------------------------------------------- |
| `HarnessAguiObserver`        | 단일 실행에 속한 소스 항목을 변환합니다.                                           |
| `HarnessAguiStreamObserver`  | 루트 스트림 하나와 출처가 표시된 인라인 하위 실행을 변환합니다.                    |
| `AguiEventProcessor`         | 동기 콜백 `(source, event) -> event or None`의 타입을 지정합니다.                  |
| `AguiObservationError`       | 잘못된 관찰, 상관관계, 재생, 이벤트 교체를 처리합니다.                             |
| `AUTHORED_INPUT_EVENT_NAMES` | 사용자가 작성한 입력과 실행 방향 조정 입력을 선택합니다.                           |
| `ContentMetadata`            | 표시, 소스, 미디어, 애플리케이션 메타데이터를 읽습니다.                            |
| `tool_result_content`        | 미디어 I/O 없이 공개 도구 값을 텍스트 또는 순서가 있는 콘텐츠 조각으로 변환합니다. |
| `fragment_custom_event`      | 크기 한도를 넘는 CUSTOM 이벤트를 분할합니다.                                       |
| `CustomEventAssembler`       | 순서대로 받은 프레임에서 완전한 CUSTOM 이벤트를 조립합니다.                        |
| `__version__`                | 설치된 배포 패키지의 버전을 읽습니다.                                              |

두 관찰자 클래스 모두 `processor=None`과 `retain_events=True`를 인수로 받습니다.

| 멤버                                   | 동작                                                              |
| -------------------------------------- | ----------------------------------------------------------------- |
| `observe(item)`                        | 새로 변환한 이벤트를 내부 상태와 분리된 튜플로 반환합니다.        |
| `event_count`                          | 처리기를 거친 후 보관된 프레임 수를 반환합니다.                   |
| `snapshot(*, start=0, stop=None)`      | 반개구간 `[start, stop)`에 있는 프레임의 복사본을 읽습니다.       |
| `await resume(history)`                | 유한한 비동기 소스 앞부분을 재생해 새 관찰자의 상태를 구성합니다. |
| `export()`                             | 이벤트 저널을 제외한 변환 재개 상태를 복사해 내보냅니다.          |
| `restore(continuation, processor=...)` | 저장한 변환 상태에서 이벤트를 보관하지 않는 관찰자를 만듭니다.    |
| `thread_id`, `run_id`                  | 연결된 소스 ID를 읽습니다. 초깃값은 `None`입니다.                 |

### 표시 API

`DisplayFold`, `DisplaySnapshot`, `DisplayContinuation`, `Item`, `StreamPosition`은 `a13n_stream_protocol.display`에서 가져옵니다.

| 연산                                                                    | 결과                                                           |
| ----------------------------------------------------------------------- | -------------------------------------------------------------- |
| `DisplayFold(run_id, *, attempt=0, full_content=False, processor=None)` | 이벤트를 변환하고 표시 상태를 누적하는 객체를 만듭니다.        |
| `fold.events(source)`                                                   | 네이티브 소스 항목을 직렬화된 AG-UI 이벤트로 변환합니다.       |
| `fold.fold(events, source=None)`                                        | 이벤트를 누적하고 시퀀스와 항목 패치를 반환합니다.             |
| `fold.export()`                                                         | 모든 항목과 재개 상태를 복사해 내보냅니다.                     |
| `DisplayFold.restore(snapshot, processor=None)`                         | 내보낸 체크포인트를 복원합니다.                                |
| `fold.capture_delta()`                                                  | 직전 캡처 이후 변경된 항목을 현재 재개 상태와 함께 복사합니다. |
| `fold.export_continuation()`                                            | 파서 상태만 별도로 복사해 내보냅니다.                          |

기본 미리보기는 텍스트·인수·결과 필드를 각각 262,144자로 제한하고 잘렸는지 표시합니다. 관찰 페이로드가 크면 기본 미리보기에는 이벤트 이름만 기록합니다. `full_content=True`는 표시 콘텐츠 전체를 유지하므로 항목이 많거나 각 항목이 클수록 대화 데이터도 커집니다. [체크포인트 절차](replay.md#restore-a-compact-display-checkpoint)에 따라 콘텐츠, 재개 상태, 이후 구간을 선택하는 위치를 함께 관리하세요.

## 사용자 정의 이벤트 분할

다음 예제는 메모리에서 이벤트를 분할하고 다시 조립해 소비자의 프레이밍 경로를 확인합니다.

```python
from ag_ui.core.events import CustomEvent
from a13n_stream_protocol import CustomEventAssembler, fragment_custom_event

original = CustomEvent(name="example.document", value={"text": "x" * 60_000})
frames = fragment_custom_event(original, identity="document-1")
assembler = CustomEventAssembler()
complete = None
for frame in frames:
    complete = assembler.accept(frame.model_dump(mode="json", by_alias=True))
assert complete is not None
assert complete["name"] == "example.document"
assert complete["value"] == original.value
assert not assembler.gap
```

`accept()`에 직렬화한 CUSTOM 엔벌로프 전체를 전달합니다. UTF-8 JSON 크기가 48 KiB 이하인 이벤트는 그대로 전달됩니다. 크기가 더 큰 이벤트는 `id`, `index`, `count`, 문자열 `data`를 담는 `a13n.stream.fragment` 프레임들로 나뉩니다. 프레임이 서로 섞여 도착할 수 있는 이벤트에는 각각 다른 ID를 사용하세요.

어셈블러가 조립을 기다리며 보관하는 한도는 기본 64 MiB와 이벤트 ID 8개입니다. 두 한도 모두 양수여야 합니다. `accept()`는 완성된 이벤트를 반환하며, 추가 프레임을 기다리거나 시퀀스를 거부하면 `None`을 반환합니다. 조각이 잘못됐거나 정보가 일치하지 않거나, 순서가 어긋나거나, 중첩됐거나, 한도를 넘으면 `gap`이 설정됩니다. 같은 어셈블러에서는 이 값이 유지됩니다.

구독을 새로 시작할 때는 새 어셈블러를 만드세요. 체크포인트에서 이어서 처리할 때는 `export()`와 `restore(state)`로 조립 중인 조각을 보존합니다. `DisplayFold`는 이 상태를 체크포인트에 포함합니다. 마지막 프레임의 누락 여부는 이벤트가 오지 않는다는 사실만으로 판단할 수 없으므로, 전송 종료와 타임아웃은 호스트에서 처리합니다.

## 입력 메타데이터와 미디어

입력 역할과 메시지 ID는 CUSTOM의 `value.event.role`, `value.event.message_id`에서 읽습니다. 메타데이터는 최상위에 남습니다. `ContentMetadata`의 기본값은 `display=True`, `source_id=None`, `media=False`입니다. `from_native()`는 딕셔너리를 읽으며, 다른 타입을 받으면 기본값을 반환합니다. 애플리케이션의 추가 메타데이터는 표시용 데이터로 보존합니다.

일반 화면에서는 `display=False`인 콘텐츠를 숨깁니다. 사용자 텍스트와 실행 방향 조정 텍스트를 선택할 때는 `AUTHORED_INPUT_EVENT_NAMES`를 사용합니다. 캐시 마커에는 표시할 콘텐츠가 없습니다. 미디어 관찰 이벤트는 `a13n.input.media`와 `media=True`를 사용합니다.

| 네이티브 입력    | 공개 설명자                                     |
| ---------------- | ----------------------------------------------- |
| 바이너리 바이트  | 종류, 미디어 타입, 크기, `payload_omitted=True` |
| HTTP(S) 파일 URL | URL과 확인 가능한 미디어 타입                   |
| 다른 URL 스킴    | 페이로드 생략                                   |
| 업로드한 파일    | 파일 ID, 제공자 이름, 미디어 타입               |

참조는 호스트의 현재 접근 정책에 따라 해석하세요. 변환 과정에서는 미디어를 가져오지 않으며 파일 접근 권한도 부여하지 않습니다. 애플리케이션에서 원본 모델 입력을 복원해야 한다면 별도로 보관하세요.

## 종료 이벤트

실행 결과에 따라 UI 동작을 결정합니다.

| 이벤트                                                    | 해석                                                              |
| --------------------------------------------------------- | ----------------------------------------------------------------- |
| `RUN_FINISHED`, 성공                                      | 완료된 결과와 사용량을 표시합니다.                                |
| `RUN_FINISHED`, `outcome.type="interrupt"`                | 보류된 호출이나 승인 요청을 호스트의 응답 처리 흐름에 전달합니다. |
| `RUN_FINISHED`, `outcome.type="cancelled"`                | 취소 상태를 표시합니다.                                           |
| `RUN_ERROR`                                               | 노출 가능한 오류 코드·메시지와 사용량을 표시합니다.               |
| `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR` | 이벤트가 가리키는 인라인 하위 실행의 표시 상태를 업데이트합니다.  |

실행이 중단된 경우 `id`는 응답할 보류 대상의 식별자이고, `toolCallId`는 대화 기록과 연결하는 모델 호출 식별자입니다. 직접 호출에서는 두 값이 같습니다. 응답의 유효성은 호스트가 최종 판단합니다. 완료 결과를 JSON으로 안전하게 표현할 수 없으면 생략하고 `rawEvent`에 `result_omitted`를 표시합니다.

소스 메타데이터는 스레드, 실행, 시퀀스, 발생 시각을 보존합니다. 종료 이벤트는 화면에 표시할 내용을 결정하고, 영속 저장과 과금의 기준은 호스트 데이터베이스에 저장된 레코드입니다.

## 처리기가 바꿀 수 있는 필드

처리기는 분할 전의 완전한 이벤트를 받습니다. `None`을 반환해 이벤트를 생략하거나, 구조 필드를 그대로 유지한 채 다음 콘텐츠 필드 중 하나를 바꿀 수 있습니다.

| 이벤트 종류                             | 변경 가능한 필드  |
| --------------------------------------- | ----------------- |
| 텍스트·추론 콘텐츠와 도구 인수의 변경분 | `delta`           |
| 암호화된 추론                           | `encrypted_value` |
| 도구 실행 결과                          | `content`         |
| 실행 완료                               | `result`          |
| 실행 오류                               | `message`         |
| CUSTOM 및 표에 없는 이벤트              | 없음              |

타입, ID, 타임스탬프, 생명주기, 소스와의 상관관계는 그대로 유지하세요. 정책상 CUSTOM의 페이로드를 숨겨야 한다면 이벤트 전체를 생략합니다. 검증은 소스 항목을 반영하기 전에 끝납니다. 처리기는 결정적이고 부수 효과가 없도록 구현하고, `observe()`가 반환된 뒤에만 이벤트 묶음을 저장하거나 발행하세요.
