---
title: 입력과 출력
description: Pydantic 또는 JSON Schema로 출력 타입을 보장하고, 멀티모달 바이너리 입력을 전달하며, 실행 환경 진입 후 프롬프트를 만들고 모든 종료 상태를 처리합니다.
---

에이전트를 빌드할 때 출력 규약을 선언하고 실행마다 텍스트 또는 멀티모달 입력을 전달합니다. 결과를 발행하기 전에 실행의 종료 상태에 따라 분기하세요.

## 타입이 지정된 출력과 JSON Schema 출력 반환

다음 오프라인 예제를 `output_example.py`로 저장한 뒤 `uv run python output_example.py`를 실행하세요.

```python
import asyncio

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic import BaseModel, Field
from pydantic_ai.models.test import TestModel


class ReviewSummary(BaseModel):
    summary: str
    files_checked: int = Field(ge=0)


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(instructions="Return a bounded review summary."),
        output_type=ReviewSummary,
        model=TestModel(
            custom_output_args={"summary": "No findings", "files_checked": 3}
        ),
    )
    result = await executable.run("Review the supplied changes.")
    output = result.output_or_raise()
    print(output.model_dump_json())  # {"summary":"No findings","files_checked":3}


if __name__ == "__main__":
    asyncio.run(main())
```

빌드 시 서로 배타적인 두 출력 규약(`output_type`, `AgentSpec.output_schema`) 중 하나를 선택합니다.

- **Python 타입 또는 `OutputSpec`(`output_type=ReviewSummary` 또는 `output_type=str`):** 검증을 마친 Python 인스턴스를 반환합니다.
- **설정에 정의한 JSON Schema(`output_type=None`과 `AgentSpec(output_schema=...)`):** `dict[str, JsonValue]`를 검증해 반환합니다.

## 모든 종료 상태 처리

스크립트에서는 `result.output_or_raise()` 또는 `result.raise_for_status()`를 호출할 수 있습니다. 대화형 호스트에서는 `result.status`에 따라 명시적으로 분기하세요.

```python
result = await executable.run("Complete the task")

if result.status == "completed":
    output = result.output_or_raise()
elif result.status == "suspended":
    pending = result.deferred  # Save result.state and resume via DeferredToolResume
elif result.status == "failed":
    failure = result.failure
else:
    pass  # "cancelled": discard partial text as a business result
```

체크포인트 저장과 `result.all_messages()` / `result.new_messages()`는 [상태와 재개](state-and-resume.md), `async with executable.stream(...)` 사용법은 [에이전트와 실행](agents-and-runs.md#stream-events), AG-UI 이벤트 변환은 [Stream Protocol](../a13n-stream-protocol/index.md)을 참고하세요.

## 멀티모달 콘텐츠 전달과 실행 환경 진입 후 입력 생성

문자열을 직접 전달하거나, 이미지와 미디어를 지원하는 모델에서 텍스트와 `BinaryContent`를 조합하세요. 에이전트가 워크스페이스 파일을 직접 선택하는 경우는 [멀티미디어 이해](multimedia-understanding.md)를 참고하세요.

```python
from pathlib import Path
from pydantic_ai import BinaryContent

result = await executable.run(
    [
        "Describe this screenshot.",
        BinaryContent(data=Path("screenshot.png").read_bytes(), media_type="image/png"),
    ]
)
```

프롬프트를 만들 때 이미 진입한 실행 환경이나 할당된 `run_id`가 필요하다면 `input_factory`를 전달하세요.

```python
from a13n_harness import RunPreparationContext


async def make_input(preparation: RunPreparationContext) -> str:
    return f"Return the review summary for Run {preparation.run_id}."


result = await executable.run(input_factory=make_input)
```
