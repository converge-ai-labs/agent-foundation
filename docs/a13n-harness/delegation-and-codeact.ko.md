---
title: 위임과 CodeAct
description: 서브에이전트로 멀티 에이전트 워크플로를 구성하거나 CodeAct에서 외부 도구를 호출하는 Python 흐름을 병렬로 실행합니다.
---

**위임**을 사용하면 전문 역할별로 프롬프트 컨텍스트와 모델을 분리할 수 있습니다. **CodeAct**를 사용하면 에이전트가 제한된 Python에서 별도의 모델 왕복 없이 도구 호출을 반복하고 결과를 필터링하며 `asyncio.gather`로 동시에 실행할 수 있습니다.

| 필요한 작업                                         | 기능                                           |
| --------------------------------------------------- | ---------------------------------------------- |
| 역할 분리 또는 전담 검토자·전문가                   | 인라인 `SubagentCapability`(`delegate`)        |
| 상위 턴이 끝난 후에도 계속하는 백그라운드 하위 작업 | [비동기 하위 실행](#asynchronous-children)     |
| 반복, 필터링, 여러 도구 병렬 호출                   | `CodeActCapability`(`run_code`, `run_program`) |

## 인라인 위임

하위 `AgentDefinition`을 선언하고 `SubagentCapability`와 `SubagentDefinition`으로 상위 에이전트에 연결합니다.

```python title="delegation_demo.py"
import os
from a13n_harness import AgentDefinition, AgentSpec, HarnessBuilder, SubagentDefinition
from a13n_harness.capabilities import SubagentCapability

reviewer = AgentDefinition(
    agent=AgentSpec(
        model=os.environ["HARNESS_MODEL"],
        instructions="Analyze the plan and report concrete architectural risks.",
    ),
    output_type=str,
    definition_id="plan-reviewer-v1",
)

parent = HarnessBuilder().build(
    AgentDefinition(
        agent=AgentSpec(
            model=os.environ["HARNESS_MODEL"],
            instructions="Delegate deep reviews to 'reviewer', then synthesize.",
        ),
        output_type=str,
        definition_id="coordinator-v1",
        capabilities=(SubagentCapability(),),
        subagents=(
            SubagentDefinition(
                name="reviewer",
                description="Reviews plans for architectural and security risks.",
                agent=reviewer,
            ),
        ),
    )
)
```

상위 에이전트는 `delegate(subagent="reviewer", prompt=...)`를 호출해 하위 스레드를 시작하고 `resume_subagent(execution_id=..., prompt=...)`를 호출해 같은 하위 스레드를 이어갑니다. 하위 실행 계보는 상위 `HarnessState`에 보존합니다.

## CodeAct

`CodeActCapability`를 활성화하고 사용할 도구 세트를 `CodeActPolicyToolset`으로 감싸세요. 모델은 `run_code`나 `run_program` 안에서 이를 비동기 Python 함수로 호출할 수 있습니다.

```python title="codeact_demo.py"
import os
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import CodeActCapability, CodeActConfig
from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
from pydantic_ai.capabilities import Capability
from pydantic_ai.toolsets import FunctionToolset


def double(value: int) -> int:
    return value * 2


math_tools = Capability(
    id="math-tools",
    toolsets=[
        CodeActPolicyToolset(
            wrapped=FunctionToolset([double], id="math-functions"),
            policy=CodeActToolPolicy(tools={"double": True}),
            reject_unknown_tools=True,
        )
    ],
)

calculator = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=str,
    capabilities=(
        math_tools,
        CodeActCapability(CodeActConfig(max_tool_calls=32, max_concurrency=8, timeout_seconds=60)),
    ),
)
```

모델은 `run_code` 안에서 `await asyncio.gather(double(value=10), double(value=20))`로 도구를 동시에 호출하고, `run_program`으로 워크스페이스의 `.codeact.py` 스크립트를 실행할 수 있습니다. `await store(key, value)`, `await load(key)`, `await forget(key)`를 사용해 여러 턴에 걸쳐 `HarnessState`에서 JSON 값을 관리할 수도 있습니다.

### 구조화한 출력 바로 제출

`CodeActConfig(allow_final_output=True)`를 설정하면 CodeAct가 같은 모델 왕복에서 구조화한 결과를 제출할 수 있습니다. 예를 들어 에이전트에 Pydantic 출력 모델을 지정합니다.

```python
import os

from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import CodeActCapability, CodeActConfig
from pydantic import BaseModel


class Answer(BaseModel):
    total: int


calculator = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=Answer,
    capabilities=(CodeActCapability(CodeActConfig(allow_final_output=True)),),
)
```

실시간 모드가 아닌 실행에서 구조화 출력을 사용하면 CodeAct 카탈로그에 `run_code`와 `run_program`의 실행 출력 함수가 표시됩니다. 이 에이전트에서는 모델이 `final_result(total=6 * 7)`로 스니펫을 끝낼 수 있습니다. 이 호출 시점에 스니펫 실행을 멈추고 인수를 검증에 넘깁니다. 스키마 검증이나 출력 검증기가 결과를 거부하면 Pydantic AI의 기본 출력 재시도 메커니즘을 통해 모델에 피드백을 보냅니다. 일반 `output_type=str`과 실시간 실행은 기존 동작을 유지합니다.

## 비동기 하위 실행

상위 턴보다 오래 지속되는 하위 실행에는 호스트의 `SubagentOperator`를 전달하세요.

```python
capability = SubagentCapability(async_enabled=True, operator=host_operator)
```

그러면 `delegate`, `subagent_info`, `wait_subagent`, `steer_subagent`, `cancel_subagent`, `resume_subagent`를 사용할 수 있습니다.

### 호스트가 관리하는 피드백

내장 인라인 하위 실행은 독립적으로 일시 정지할 수 없으므로 `RunBindings.deferred_tools_supported=False`를 설정합니다. 비동기 `SubagentOperator`를 쓰는 경우 하위 실행이 보류되는 질문이나 승인 요청을 만나면 `suspended`로 전환하고 `HarnessState`를 저장합니다. 호스트가 사용자 피드백을 받으면 `DeferredToolResume`으로 재개합니다.
