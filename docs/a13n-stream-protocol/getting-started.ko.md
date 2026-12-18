---
title: Stream Protocol 빠른 시작
sidebarTitle: 빠른 시작
description: Python에서 Harness의 실시간 실행 스트림을 타입이 지정된 AG-UI 이벤트로 변환하고 텍스트 변경분, 도구 호출, 최종 결과를 확인합니다.
---

이 예제는 테스트 모델로 Harness를 실행하고 이벤트마다 JSON 객체 하나를 출력합니다. 에이전트 실행과 애플리케이션의 저장·전송 처리가 어디서 나뉘는지 확인할 수 있습니다. Python 3.13과 `uv`가 필요하며, 모델 자격 증명은 필요하지 않습니다.

## 소스 체크아웃 준비

저장소를 복제하고 잠금 파일에 정의된 Stream Protocol 의존성을 설치합니다.

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-stream-protocol
```

이 디렉터리에서 나머지 단계를 진행하세요. 기존 애플리케이션에 적용하려면 배포된 `a13n-stream-protocol` 패키지를 설치하고 해당 릴리스의 문서를 참고하세요. 패키지는 호환되는 Harness 버전을 정확히 고정합니다.

## 한 번의 실행을 이벤트로 변환

다음 코드를 `stream_example.py`로 저장하세요.

```python
import asyncio

from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent
from a13n_stream_protocol import HarnessAguiObserver
from ag_ui.core import Event
from pydantic import TypeAdapter
from pydantic_ai.models.test import TestModel


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=TestModel(custom_output_text="Hello from the stream"),
    )
    observer = HarnessAguiObserver()
    adapter = TypeAdapter(Event)
    terminal = None

    # This example has no children: every item belongs to the same Run.
    async with executable.stream("Say hello") as stream:
        async for item in stream:
            for event in observer.observe(item):
                print(adapter.dump_json(event, by_alias=True).decode())
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None
    assert terminal.output_or_raise() == "Hello from the stream"
    assert observer.snapshot()


if __name__ == "__main__":
    asyncio.run(main())
```

예제를 실행합니다.

```console
uv run python stream_example.py
```

모든 단언문을 통과하면 프로그램이 종료됩니다. 출력에서 `RUN_STARTED`, `Hello from the stream`이 포함된 텍스트, `RUN_FINISHED`를 확인하세요. 공개 `CUSTOM` 관찰 이벤트도 함께 표시됩니다. ID와 타임스탬프는 실행할 때마다 달라집니다.

이 루프는 세 단계로 동작합니다.

1. `executable.stream()`은 Agent를 실행하고 Harness의 공개 항목을 순서대로 내보냅니다. 컨텍스트 관리자는 해당 범위의 리소스를 정리합니다.
2. `observer.observe(item)`은 항목 하나를 타입이 지정된 AG-UI 이벤트 0개 이상으로 변환합니다.
3. `dump_json(..., by_alias=True)`는 `messageId`처럼 전송 형식에서 사용하는 필드 이름으로 출력합니다. 호스트는 예제의 출력 코드 대신 이벤트를 저장하거나 전송할 수 있습니다.

출력은 JSON Lines 형식입니다. SSE 엔드포인트에서 전달할 때는 이벤트에 SSE 프레이밍을 추가합니다.

## 하위 실행 또는 동시 실행 추가

루트 스트림에 인라인 하위 실행의 관찰 결과가 포함된다면 `HarnessAguiStreamObserver`를 사용하세요. 이 관찰자는 루트 스트림 안에서 각 하위 실행의 출력을 추적합니다. 독립적으로 실행하는 각 루트 실행과 비동기 하위 실행에는 별도의 관찰자를 사용하세요. 같은 스레드에서 시작한 별개 실행에도 이 원칙이 적용됩니다.

위임을 추가할 때는 [스트림 관찰자 예제](events.md#observe-a-harness-run)를 참고하세요. 빠른 시작 예제의 단일 실행 관찰자는 다른 실행의 관찰 항목을 거부합니다.

## 전송 계층 연결

실제 서비스에 연동하려면 출력 부분을 호스트의 저장·전달 함수로 교체하세요. 새 이벤트 묶음을 한 번만 발행하고, 재연결한 소비자가 어떤 정보를 복구할 수 있게 할지 정합니다.

| 소비자 요구 사항            | 호스트 설정                                                                                                 |
| --------------------------- | ----------------------------------------------------------------------------------------------------------- |
| 실시간 이벤트를 외부에 저장 | `retain_events=False`로 설정하고 `observe()`가 반환하는 묶음을 저장합니다.                                  |
| 프로세스 안에서 이벤트 확인 | 기본 이벤트 저널을 유지하고 `snapshot()`을 읽습니다.                                                        |
| 메시지와 도구 호출 복원     | `DisplayFold`를 사용해 [표시 상태 체크포인트](replay.md#restore-a-compact-display-checkpoint)를 저장합니다. |

전송 계층에서 영속 ID, 순서, 보존 방식, 재생에서 실시간 전송으로 넘어가는 경계를 정의하세요. 이벤트 전달에 공백이 생겼을 때 클라이언트에 알릴 방법을 정하고, 이벤트를 발행하기 전에 공개 범위 정책을 적용합니다. 이 결정은 애플리케이션이 담당하고, Stream Protocol은 이벤트 변환과 표시 상태를 제공합니다.

## 다음 단계

[이벤트와 처리기](events.md)에서 실시간 스트림을 연결하고 내용을 필터링하는 방법을 확인하세요. [재생과 복구](replay.md)에서는 전송이 중단된 메시지를 복원한 뒤 중단 없이 전달했을 때와 최종 내용이 같은지 검증합니다.
