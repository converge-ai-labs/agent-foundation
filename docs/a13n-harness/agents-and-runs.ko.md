---
title: 에이전트와 실행
description: Python에서 재사용 가능한 ExecutableAgent를 빌드하고, 매번 새 RunBindings로 턴을 실행하거나 스트리밍하며, 실행 방향 조정과 한도 및 복구 정책을 설정합니다.
---

`AgentSpec`으로 재사용 가능한 `ExecutableAgent`를 하나 빌드한 뒤, 최종 결과가 필요하면 `run()`, 실시간 이벤트가 필요하면 `stream()`을 호출합니다. 호출마다 새 실행을 시작하며, `previous_state=first.state`를 전달하면 같은 스레드를 이어갑니다.

## 에이전트 빌드 및 실행

다음 오프라인 예제를 `runs.py`로 저장한 뒤 `uv run python runs.py`를 실행하세요.

```python title="runs.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import (
    AgentSpec,
    HarnessBuilder,
    HarnessEvent,
    HarnessRunResultEvent,
    RunBindings,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turn = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turn}"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt="Answer concisely."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("Draft a plan")
    print(first.output_or_raise())

    async with executable.stream(
        "Review the plan",
        previous_state=first.state,
        bindings=RunBindings.embedded(metadata={"stage": "review"}),
    ) as stream:
        async for item in stream:
            if isinstance(item, HarnessEvent):
                print(f"event {item.sequence}")
            elif isinstance(item, HarnessRunResultEvent):
                print(item.result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

### 빌드 시 전달할 입력

| 입력                           | 설정 위치                                    |
| ------------------------------ | -------------------------------------------- |
| 프롬프트, 모델 ID, 설정, 예산  | `AgentSpec`                                  |
| 타입이 지정된 출력 규약        | `output_type` 또는 `AgentSpec.output_schema` |
| 구체적인 모델 인스턴스         | `model` (`AgentSpec.model=None`으로 설정)    |
| 도구 및 기능 동작              | `capabilities`                               |
| 미들웨어 및 서브에이전트       | `plugins`, `subagents`                       |
| 중단된 모델 호출의 재시도 정책 | `model_recovery`                             |

## 실행 결과 받기

일반적인 성공 경로에서는 `result.output_or_raise()`를 호출합니다. 상태별 처리가 필요하면 `result.status`로 분기하세요.

| 상태        | 다음 단계                                                     | 주요 필드                             |
| ----------- | ------------------------------------------------------------- | ------------------------------------- |
| `completed` | `output`을 사용하고, 이어서 실행할 경우 `state`를 저장합니다. | `output`, `state`, `usage`            |
| `suspended` | 보류한 도구의 결과나 승인을 수집한 뒤 재개합니다.             | `state`, `deferred`, `suspend_reason` |
| `failed`    | `failure`를 확인하고 `state` 보존 여부를 결정합니다.          | `failure`, 선택적 `state`             |
| `cancelled` | 취소를 처리하고 남아 있는 부분 `state`가 있으면 확인합니다.   | 선택적 `state`                        |

전체 기록은 `all_messages()`로 읽고, 이번 실행에서 추가한 메시지는 `new_messages()`로 읽습니다. 체크포인트 저장은 [상태와 재개](state-and-resume.md), 도구 호출 보류는 [클라이언트 도구](client-tools.md)를 참고하세요.

## 이벤트 스트리밍

`executable.stream(...)`은 두 타입의 항목을 내보냅니다. 각 항목에는 `thread_id`, `run_id`, 단조 증가하는 `sequence`가 포함됩니다.

- `HarnessEvent`: 네이티브 에이전트 이벤트와 Harness 확장 이벤트입니다.
- `HarnessRunResultEvent`: 실행 리소스가 닫힌 뒤 전달하는 최종 결과입니다.

스트림은 처음부터 끝까지 `async with` 안에서 소비하세요. 이벤트를 AG-UI로 변환하려면 [Stream Protocol](../a13n-stream-protocol/index.md)을 사용합니다.

### 진행 중인 스트림 조작

| 연산                                       | 용도                                                     |
| ------------------------------------------ | -------------------------------------------------------- |
| `stream.context` / `stream.usage`          | 활성 `AgentContext` 또는 현재 사용량을 확인합니다.       |
| `await stream.export_state()`              | 안전하게 옮길 수 있는 가장 최근 체크포인트를 내보냅니다. |
| `await stream.steer(input, input_id=None)` | 실행 중에 방향을 조정하는 안내를 큐에 넣습니다.          |
| `stream.cancel()`                          | 취소를 요청합니다.                                       |
| `stream.result`                            | 종료 이벤트가 도착하면 최종 결과를 읽습니다.             |

## 실행마다 새 바인딩 사용

루트 실행, 재개 실행, 하위 실행마다 새 `RunBindings`를 만들어 요청 범위의 협력 객체, 식별자, 실행 환경 권한, 메타데이터를 전달합니다.

```python
from a13n_harness import HarnessObservationContext

bindings = RunBindings.embedded(
    metadata={"request_kind": "interactive"},
    observation=HarnessObservationContext(
        name="interactive-agent-run",
        labels=("interactive",),
        metadata={"channel": "web"},
    ),
)
result = await executable.run("Summarize the change", bindings=bindings)
```

활성 바인딩은 저장하는 `HarnessState`에 넣지 않습니다. 입력을 만들 때 실행 환경에 먼저 진입해야 한다면 `input_factory=make_input`을 전달하세요.

## 정의 구성

### 프리셋 불러오기 및 조정

YAML 프리셋을 불러오고 `with_updates()`로 불변 변형을 만듭니다.

```python
preset = AgentSpec.from_file("research-agent.yaml")
local = preset.with_updates(
    model_settings={"temperature": 0.1, "max_tokens": 8_000},
    toolset_instructions=False,
)
```

- `system_prompt`는 정적 프롬프트 블록을 설정합니다. 저장된 기록을 바탕으로 이어서 실행하면 이 블록도 자동으로 갱신됩니다.
- `instructions`는 요청별 지시를 전달합니다. 도구 세트의 자동 안내를 끄려면 `toolset_instructions=False`를 설정합니다.

### 사용량 한도와 재시도

```python
from pydantic_ai.usage import UsageLimits

spec = AgentSpec(
    usage_limits=UsageLimits(request_limit=100, total_tokens_limit=200_000),
    retries={"tools": 2, "output": 1},
)
```

- Harness 기본 한도는 실행당 모델 요청 `1,000`회입니다. 한도를 없애려면 `UsageLimits(request_limit=None)`을 전달하세요. `run()`에 `usage_limits=`를 전달하면 정의에 있는 예산 전체를 교체합니다.
- `AgentSpec.retries`의 기본값은 도구 실패 시 `5`회, 출력 검증 실패 시 `3`회입니다.
- 중단된 모델 스트림의 복구 정책은 `HarnessBuilder().build(...)`에 `model_recovery=ModelRecoveryPolicy(...)`를 전달해 설정합니다.

### 콜드 스타트 시 결과 보존

마지막 모델 응답 후 한 시간 동안 실행이 없으면 Harness는 이미 소비한 오래된 도구 결과의 과도하게 긴 문자열을 자동으로 줄입니다. 읽어 온 `SKILL.md`는 예외입니다. 이 동작은 `AgentSpec`에서 조정하거나 끌 수 있습니다.

```python
from a13n_harness.filters import ColdStartFilterConfiguration

spec = AgentSpec(cold_start_filter=ColdStartFilterConfiguration(idle_seconds=3_600))
disabled = spec.with_updates(cold_start_filter=None)
```

## 관련 가이드

- [모델](models.md): 모델 선택, 별칭, 특성, 요청 선호도
- [사용량과 한도](usage-and-limits.md): 토큰 집계 및 비용 추적
- [관찰](observation.md): 상관관계 ID와 OpenTelemetry 추적
- [호스팅](hosting.md): 프로덕션 구성 및 리소스 정리
