---
title: 사람이 개입하는 도구
sidebarTitle: 사람의 개입
description: ask_user_question으로 Python 에이전트 실행을 일시 정지하고, 애플리케이션에서 구조화한 선택 양식을 표시한 뒤 답변을 해당 호출과 연결해 실행을 재개합니다.
---

`UserInteractionCapability`는 에이전트에 `ask_user_question` 도구를 제공합니다. 도구는 구조화한 선택지를 사용자에게 제시할 수 있도록 현재 실행을 `status == "suspended"` 상태로 종료합니다. 응답을 받으면 `DeferredToolResume`으로 새 실행에서 이어갑니다.

## `ask_user_question`으로 일시 정지 및 재개

`question_demo.py`로 저장한 뒤 `uv run python question_demo.py`를 실행하세요.

```python title="question_demo.py"
import asyncio
import json
from a13n_harness import AgentSpec, DeferredToolResume, HarnessBuilder, RunBindings
from a13n_harness.capabilities import AskUserQuestionRequest, UserInteractionCapability
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

question = {
    "questions": [{
        "question": "Which scope should be used?",
        "header": "Scope",
        "options": [
            {"label": "Focused", "description": "Change only the selected component."},
            {"label": "Broad", "description": "Change the whole repository."},
        ],
        "multiSelect": False,
    }]
}


async def respond(messages, info):
    returns = [
        p for m in messages if isinstance(m, ModelRequest)
        for p in m.parts if isinstance(p, ToolReturnPart)
    ]
    if not returns:
        yield {0: DeltaToolCall(name="ask_user_question", json_args=json.dumps(question), tool_call_id="q-1")}
    else:
        yield "Proceeding with the focused scope."


executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=respond),
    capabilities=(UserInteractionCapability(),),
)


async def main() -> None:
    first = await executable.run("Clarify the scope.", bindings=RunBindings.embedded())
    assert first.status == "suspended" and first.state is not None and first.deferred is not None
    call = first.deferred.calls[0].target_call
    pending = AskUserQuestionRequest.model_validate(call.args_as_dict())

    answer = {"answers": {pending.questions[0].question: "Focused"}}
    second = await executable.run(
        bindings=RunBindings.embedded(),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(
            first.deferred,
            first.deferred.build_results(calls={call.tool_call_id: answer}),
        ),
    )
    print(second.output_or_raise())


asyncio.run(main())
```

입력을 기다리기 위해 멈출 수 없는 실행에서는 `RunBindings.deferred_tools_supported=False`를 설정합니다. 정적으로 승인이 필요한 도구도 모델에 노출하기 전에 걸러내려면 `RunBindings(unattended=True)`를 설정하세요. [무인 실행](managed-tools.md#unattended-runs)을 참고하세요.

## 요청 및 답변 스키마

### 요청(`AskUserQuestionRequest`)

| 필드          | 타입   | 제약                                                                  |
| ------------- | ------ | --------------------------------------------------------------------- |
| `questions`   | 배열   | 질문 객체 1~4개                                                       |
| `question`    | 문자열 | 1~8,192자, 같은 호출 안에서 고유해야 합니다.                          |
| `header`      | 문자열 | 1~12자                                                                |
| `options`     | 배열   | 질문마다 `{label, description}` 객체 2~4개                            |
| `multiSelect` | 불리언 | 선택 필드입니다. 기본값은 `false`이며 `by_alias=True`로 직렬화합니다. |

### 답변(`UserQuestionAnswers`)

`answers`에는 각 질문의 정규화된 `question` 문자열을 그대로 키로 사용합니다(`questions[i].question`과 일치해야 합니다). 값으로 선택지의 `label`, `multiSelect`가 `true`일 때는 라벨 배열, 또는 자유 입력 문자열 하나 이상을 지정합니다. 최상위 `response`를 함께 또는 별도로 전달할 수도 있습니다.

```json
{
  "answers": {
    "Which scope should be used?": "Focused",
    "Which outputs do you need?": ["Code", "Docs"]
  }
}
```

사용자가 거부하거나 응답 기한이 지나면 모델에 거부 사실이 전달되도록 명시적인 도구 실패를 반환하세요. 내장 Harness에서는 `ToolFailed`, Service에서는 `"status": "failed"`를 사용합니다.

## Service에서 대기 중인 실행 재개

Service에서는 `Idempotency-Key`와 함께 `POST /api/v1/runs/{run_id}/resume`에 답변을 제출합니다. 보류 중인 `approvals`와 `calls`를 모두 포함하세요.

```json
{
  "approvals": {},
  "calls": {
    "q-1": {
      "status": "returned",
      "value": {
        "answers": {
          "Which scope should be used?": "Focused"
        }
      }
    }
  }
}
```

전체 클라이언트 워크플로는 [Service 대기 실행](../a13n-service/agents-and-runs.md#resume-a-waiting-run)과 [SDK 가이드](../a13n-service/sdks.md)를 참고하세요.
