---
title: 상태와 재개
description: 대화 체크포인트를 저장하고 HarnessState를 JSON으로 직렬화하며, 스레드를 분기하고 사용자 승인 뒤에 에이전트 실행을 재개합니다.
---

`HarnessState`는 이식 가능한 Pydantic 체크포인트입니다. 스레드의 `thread_id`, 메시지 기록, 작업 메모·CodeAct `store` 값·하위 실행 계보 같은 Capability별 상태를 담습니다. 자격 증명, 활성 소켓, 호스트 정책은 `RunBindings`에만 둡니다.

## 스레드 이어가기, 직렬화, 분기

```python title="continue_thread.py"
import os
from a13n_harness import AgentSpec, HarnessBuilder, HarnessState

executable = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=str,
)

# Turn 1 -> serialize to JSON for PostgreSQL / SQLite / disk
first = await executable.run("Remember code 8492.")
saved_json = first.state.model_dump_json()

# Turn 2 -> restore and continue the same thread_id in a new run_id
restored = HarnessState.model_validate_json(saved_json)
second = await executable.run("What code did I give you?", previous_state=restored)

# Or fork into an independent branch with a fresh thread_id
branch = restored.fork()
forked_result = await executable.run("Try an alternate approach.", previous_state=branch)
```

스트리밍 중(`async with executable.stream(...) as stream:`)에는 `await stream.export_state()`를 호출해 안전한 중간 체크포인트를 받습니다. 실행 리소스를 모두 정리한 뒤에는 최종 `HarnessRunResultEvent.result.state`를 읽으세요.

## 구조화된 일시 정지

도구가 승인(`ask`) 또는 외부·사용자 입력(`ask_user_question`이나 클라이언트 도구)을 요청하면 실행이 `result.status == "suspended"`, `result.state`, `result.deferred`(`deferred.approvals`, `deferred.calls`)를 남기고 정상적으로 닫힙니다.

### 보류된 실행을 재개하다 중단된 경우 복구

`result.state`와 `result.deferred`를 함께 저장합니다. 답변이나 승인을 모은 뒤 `DeferredToolResume`을 사용해 새 실행에서 이어가세요. 스트리밍 재개 도중 첫 모델 단계가 커밋되기 전에 중단되면 내보낸 체크포인트와 `stream.pending_deferred_input`을 짝지어 저장합니다.

```python
from a13n_harness import DeferredToolResume

answers = first.deferred.build_results(
    approvals={approval_call_id: True},
    calls={question_call_id: {"answers": {"Which scope?": "Focused"}}},
)
resumed = await executable.run(
    previous_state=first.state,
    deferred_resume=DeferredToolResume(first.deferred, answers),
)
```

## 결과가 없는 도구 호출 재개

도구 묶음을 실행하다 프로세스가 중단된 뒤 중간 체크포인트에서 재개하면, Harness는 명시적인 `recovery_retryable()` 선언과 재개 정책으로 결과가 없는 호출의 처리 방식을 결정합니다. 안전하다고 선언한 호출만 새 권한으로 다시 실행합니다. 멱등하지 않은 호출은 중단됐다고 표시해 모델이 외부 상태를 먼저 확인하도록 합니다.

## 호스트 체크포인트

워커가 여러 개인 프로덕션 호스트에서는 다음과 같이 처리하세요.

1. 스레드별 리스와 펜스로 체크포인트 쓰기를 보호해 권한이 만료된 워커가 최신 진행 상태를 덮어쓰지 못하게 합니다.
2. 클라이언트에 완료를 알리기 전에 `result.state`, 실행 환경 상태, `MemoryCursors`, 보류 중인 `deferred` 엔벌로프를 원자적으로 커밋합니다.
3. 실패한 경우(`result.status == "failed"`) `result.failure`를 검사해 `result.state`를 보존할지 이전 턴 체크포인트로 돌아갈지 결정합니다.
