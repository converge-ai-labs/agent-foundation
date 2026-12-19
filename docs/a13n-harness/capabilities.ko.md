---
title: 기능 구성 요소
description: 파일 도구, 웹 검색, 셸 검토, 작업 상태, 반복 감지, 사용자 정의 Capability 등 모듈식 에이전트 기능을 Harness에서 조합합니다.
---

**Capability**는 에이전트에 도구, 지시, 컨텍스트, 메모리, 생명주기 훅과 같은 기능을 추가합니다. 실행 객체를 빌드할 때 Capability를 조합하고, 요청 범위의 클라이언트는 `RunBindings`로 공급합니다.

## 사용자 정의 Capability 추가

`capability_demo.py`로 저장한 뒤 `uv run python capability_demo.py`를 실행하세요.

```python title="capability_demo.py"
import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

from a13n_harness import AgentContext, AgentSpec, HarnessBuilder, RunBindings
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


@dataclass(kw_only=True)
class PolicyInstructionsCapability(AbstractCapability[AgentContext]):
    instructions: str
    id: str | None = "policy-instructions"

    @classmethod
    def get_serialization_name(cls) -> str:
        return "policy_instructions"

    def get_instructions(self) -> str:
        return self.instructions


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del messages, info
    yield "Capability instructions received."


executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=respond),
    capabilities=(PolicyInstructionsCapability(instructions="Explain assumptions."),),
)


async def main() -> None:
    result = await executable.run("Check the setup.", bindings=RunBindings.embedded())
    print(result.output_or_raise())


asyncio.run(main())
```

## 기능을 조합하는 위치

| 소스                      | 연결 방법                                                              |
| ------------------------- | ---------------------------------------------------------------------- |
| Python 애플리케이션       | `HarnessBuilder.build(..., capabilities=...)`                          |
| 이식 가능한 `AgentSpec`   | `AgentSpec.capabilities`에 직렬화한 내장 Capability 명세를 지정합니다. |
| 활성화한 Harness 플러그인 | `plugin.get_capabilities()`에서 인스턴스를 반환합니다.                 |
| 실행별 MCP                | `RunBindings.capabilities`에서 MCP를 조합합니다.                       |

기능별 클라이언트(`web`, `document_converter`, `skill_selection`, `task_state` 등)는 타입이 지정된 `RunBindings`의 해당 전용 필드로 전달하세요.

## 내장 Capability

| 범주                 | Capability                                                                      | 가이드                                      |
| -------------------- | ------------------------------------------------------------------------------- | ------------------------------------------- |
| 실행 환경과 파일     | `DynamicEnvironmentCapability`, `FileContextCapability`                         | [실행 환경](environments.md)                |
| 컨텍스트와 작업 상태 | `RuntimeContextCapability`, `WorkingStateCapability`, `CompactionCapability`    | [컨텍스트와 작업 상태](context.md)          |
| 위임과 CodeAct       | `SubagentCapability`, `CodeActCapability`                                       | [위임과 CodeAct](delegation-and-codeact.md) |
| 스킬과 메모리        | `SkillsCapability`, `FileMemoryCapability`, `RecordMemoryCapability`            | [스킬](skills.md), [메모리](memory.md)      |
| 웹과 MCP             | `WebCapability`, `ToolSearchCapability`                                         | [MCP](mcp.md), [도구 검색](tool-search.md)  |
| 안전 및 제어         | `LoopDetectionCapability`, `ShellReviewCapability`, `UserInteractionCapability` | [사람의 개입](human-in-the-loop.md)         |

## 반복 동작 감지

`LoopDetectionCapability`를 추가하면 도구 호출이나 결과가 반복되거나, 몇 가지 패턴이 번갈아 나타나거나, 텍스트가 반복되는 경우를 감지할 수 있습니다.

- `action="nudge"`(기본값): 모델에 다른 접근법을 시도하라고 안내합니다.
- `action="error"`: 반복을 감지하면 실행을 즉시 실패 처리합니다.
- 의도적으로 폴링하는 경우 임계값을 높이거나 `repeated_call_threshold=None` / `repeated_result_threshold=None`으로 설정합니다.

## Object Store로 원본 미디어 재사용

Object Store를 연결하면 큰 도구 출력과 바이너리 미디어를 한 번만 저장합니다. 이후 턴에는 가벼운 참조를 전달해 대화 기록에 base64 페이로드를 반복해서 담지 않습니다.

### 객체 참조 전송

`object_ref_tools`의 매칭 규칙(정확한 도구 이름 또는 `*` 와일드카드)으로 어느 도구에 객체 참조 전송을 적용할지 지정합니다. Harness는 권한 확인과 승인 후 도구를 실행할 때 객체 참조를 다시 base64 문자열로 변환합니다. 대화 기록과 승인 카드에는 가벼운 참조가 남습니다.

호스트 설정은 [Harness UI](../a13n-harness-ui/configuration.md#object-store)와 [Service](../a13n-service/agent-configuration.md#reuse-media-between-tools)를 참고하세요.
