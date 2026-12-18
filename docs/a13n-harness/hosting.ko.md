---
title: 호스트 애플리케이션에 내장
description: 체크포인트 영속 저장, 도구 실행 유지, 실행마다 갱신하는 권한 바인딩, 이벤트 스트리밍을 갖춘 멀티테넌트 Python 호스트를 구성합니다.
---

**호스트**는 Harness를 감싸는 애플리케이션입니다. 신뢰할 수 있는 에이전트 정의를 재구성하고 `RunBindings`로 실행별 자격 증명과 실행 환경 소스를 공급합니다. 또 이벤트를 스트리밍하고 수락한 `HarnessState` 체크포인트를 영속 저장합니다. 실행 가능한 전체 예제는 [`examples/agent-app`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app)을 참고하세요.

```mermaid
sequenceDiagram
    participant Client
    participant Host
    participant Harness
    Client->>Host: Submit input
    Host->>Harness: stream(input, previous_state, fresh RunBindings)
    Harness-->>Host: HarnessEvent ..., then HarnessRunResultEvent
    Host->>Host: Validate status & atomically persist state
    Host-->>Client: Confirm durable outcome
```

## 신뢰할 수 있는 정의 재구성

직렬화할 수 있는 애플리케이션 설정과 리비전을 데이터베이스에 저장합니다. 신뢰하는 Python 팩터리로 모델, Capability, 플러그인, 서브에이전트를 구성한 뒤 `HarnessBuilder().build(...)`로 만든 실행 객체를 리비전이 유지되는 동안 캐시하세요. 도구 카탈로그가 큰 경우 [ToolSearch](tool-search.md#host-integration)로 소스를 조합합니다.

## 대화 턴이 끝나도 도구 실행 유지

호스트 프로세스가 살아 있는 동안 `ToolExecutionRuntime` 하나를 유지합니다. CodeAct 상태를 사용한다면 스레드별로 `CodeActStateOwner`도 하나씩 유지하세요. 그러면 지원하는 셸과 러너 호출이 여러 턴에 걸쳐 백그라운드에서 진행됩니다.

```python
from a13n_harness import (
    AgentSpec,
    CodeActStateOwner,
    HarnessBuilder,
    RunBindings,
    ToolExecutionConfig,
    ToolExecutionRuntime,
)
from a13n_harness.capabilities import ToolExecutionCapability


async def run_host(model) -> None:
    runtime = ToolExecutionRuntime()
    thread_values = CodeActStateOwner()
    try:
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=model,
            capabilities=(
                ToolExecutionCapability(
                    ToolExecutionConfig(mode="auto", foreground_wait_seconds=5.0)
                ),
            ),
        )
        result = await executable.run(
            "Start the task",
            bindings=RunBindings.embedded(tool_execution=runtime, codeact_state=thread_values),
        )
        print(result.output_or_raise())
    finally:
        await runtime.close(timeout_seconds=5.0)
        await runtime.join()
```

바인딩한 에이전트는 `tool_execution_info`, `tool_execution_result`, `tool_execution_wait`, `tool_execution_cancel`을 받습니다. 활성 스트림의 방향을 조정할 때는 `await stream.steer(msg)`로 큐에 넣거나, `immediate=True`로 즉시 인계를 요구하거나, `immediate=True, best_effort=True`로 가능한 경우에 즉시 인계합니다.

## 권한 갱신과 요청 발송 전 검사

새 실행마다 새 `RunBindings`에 식별 정보, 자격 증명, `RequestContext(headers={...})`, `EnvironmentSource` 마운트를 구성합니다. `HarnessState`에는 대화 기록과 직렬화할 수 있는 Capability 상태만 저장됩니다.

### 발송 전에 모델 호출 검사

호스트가 외부로 보내는 모델 요청을 발송 전에 매번 허용할지 결정하거나 요청률을 제한해야 한다면 `RunBindings(model_call_check=...)`(`check(ModelCall)`)를 연결하세요. 과금 정보와의 상관관계는 [사용량 레코드](usage-and-limits.md#usage)로 확인합니다.

## 이벤트와 스트리밍

`async with executable.stream(...) as stream:` 안에서 모든 `HarnessEvent` 항목을 소비합니다. 실행 리소스를 정리한 뒤 발행하는 마지막 `HarnessRunResultEvent`까지 기다려 `result.status`를 확인하세요. 수락한 `HarnessState`는 실행 환경 상태, 보류 호출, 워커의 리스·펜스와 함께 원자적으로 커밋합니다([호스트 체크포인트](state-and-resume.md#host-checkpointing)).
