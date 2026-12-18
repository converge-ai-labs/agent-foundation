---
title: 도구와 의존성
description: 타입이 지정된 Python 함수 도구를 Capability에 등록하고, RunContext[AgentContext]를 읽으며, 실행별 애플리케이션 서비스를 안전하게 바인딩합니다.
---

모델에 타입이 지정된 Python 함수나 비동기 코루틴을 노출하려면 `Capability`에 등록하고 이를 `HarnessBuilder().build(...)`에 전달하세요. Pydantic AI는 JSON Schema를 생성하고 인수를 검증하며, Harness는 출력 한도와 실행 생명주기를 관리합니다.

## 오프라인에서 함수 도구 실행

다음 독립 실행 예제를 `tools_example.py`로 저장한 뒤 `uv run python tools_example.py`를 실행하세요.

```python title="tools_example.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelMessage, ToolReturnPart
from pydantic_ai.models.function import (
    AgentInfo,
    DeltaToolCall,
    DeltaToolCalls,
    FunctionModel,
)


def double(value: int) -> int:
    """Return twice the supplied integer."""
    return value * 2


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str | DeltaToolCalls]:
    del info
    results = [
        part.content
        for message in messages
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == "double"
    ]
    if results:
        yield f"Result: {results[-1]}"
    else:
        yield {
            0: DeltaToolCall(
                name="double", json_args='{"value": 4}', tool_call_id="call-double"
            )
        }


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
        capabilities=(Capability(id="math", tools=[double]),),
    )
    result = await executable.run("Double four.")
    print(result.output_or_raise())  # Result: 8


if __name__ == "__main__":
    asyncio.run(main())
```

타입 어노테이션은 모델에 노출할 매개변수를 정하고, 독스트링은 도구를 호출할 조건을 설명합니다. 도구 그룹이 큰 경우 `pydantic_ai.toolsets`의 `FunctionToolset([...], id="...")`으로 함수들을 묶어서 `Capability(toolsets=[...])`에 넣습니다.

## 현재 실행에 접근

도구에 실행 식별자, 실행 환경, 플러그인, 상태, 크기가 제한된 JSON 메타데이터가 필요하면 첫 번째 매개변수를 `ctx: RunContext[AgentContext]`로 선언합니다. Harness는 `ctx`를 모델 스키마에 노출하지 않고 자동으로 주입합니다.

```python
from a13n_harness import AgentContext, RunBindings
from pydantic_ai import RunContext


def request_label(ctx: RunContext[AgentContext]) -> str:
    """Return the application's label for this request."""
    label = ctx.deps.metadata.get("request_label", "unlabeled")
    if not isinstance(label, str):
        raise TypeError("request_label must be a string")
    return label


# Pass per-Run JSON metadata via RunBindings:
# bindings = RunBindings.embedded(metadata={"request_label": "support-triage"})
```

`ctx`는 메시지, 사용량, 한도를 제공합니다. `ctx.deps`(`AgentContext`)는 `run_id`, `thread_id`, `instance`, `environment`, `plugins`, `state`, `metadata`를 제공합니다. 자격 증명과 활성 클라이언트는 `metadata`나 `HarnessState`에 넣지 마세요.

## 애플리케이션 의존성 공급

Harness의 Pydantic AI 의존성 타입은 `AgentContext`로 고정되므로 별도의 `deps_type`은 전달하지 않습니다. 실행 객체의 수명에 맞는 서비스 바인딩 방식을 선택하세요.

| 애플리케이션 패턴                 | 의존성 공급 방식                                                                                                                                                  |
| --------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 요청마다 실행 객체 빌드           | 권한을 부여한 서비스를 도구 함수가 클로저로 캡처합니다.                                                                                                           |
| 요청 간에 실행 객체 하나를 재사용 | `AbstractCapability[AgentContext].for_run(ctx)` 또는 [Harness 플러그인](plugins.md#plugin-lifecycle)(`ctx.deps.plugins.require(...)`)에서 새 서비스를 가져옵니다. |
| 내장 연동 사용                    | 타입이 지정된 해당 `RunBindings` 필드(`environment`, `web`, `document_converter` 등)로 전달합니다.                                                                |

한 요청에만 쓰는 실행 객체는 미리 권한을 부여한 서비스를 클로저로 캡처하세요. 데이터베이스 트랜잭션은 개별 도구 쿼리의 범위로 제한합니다.

```python
from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.capabilities import Capability


async def inspect_inventory(inventory, model):
    async def stock_count(sku: str) -> int:
        """Look up stock for one product in the current authorized inventory."""
        return await inventory.stock_count(sku)

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=model,
        capabilities=(Capability(id="inventory", tools=[stock_count]),),
    )
    return await executable.run("Check stock for SKU-123")
```

## 도구 실행 경로, 재시도, 출력 한도

| 작업                                                  | 연동 방식                                                                   |
| ----------------------------------------------------- | --------------------------------------------------------------------------- |
| 신뢰하는 Python 애플리케이션 코드 실행                | `Capability(tools=[...])`의 Python 함수                                     |
| 샌드박스 정책에 따라 파일 편집 또는 명령 실행         | [관리형 도구](managed-tools.md)와 [실행 환경](environments.md)              |
| 외부 도구 서버 호출                                   | [MCP](mcp.md)                                                               |
| 사용자 승인 또는 프런트엔드 실행을 기다리며 일시 정지 | [사람의 개입](human-in-the-loop.md) 또는 [클라이언트 도구](client-tools.md) |
| Python에서 여러 도구 오케스트레이션                   | [위임과 CodeAct](delegation-and-codeact.md)                                 |

인수 검증에 실패하면 최대 `AgentSpec.retries`회까지 구조화된 재시도 메시지를 모델에 전달합니다. 멱등하지 않은 변경을 반복하기 전에 외부 상태를 확인하세요. 너무 큰 도구 출력은 모델 기록에 들어가기 전에 자동으로 크기가 제한됩니다.
