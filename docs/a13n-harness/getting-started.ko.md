---
title: Harness 빠른 시작
sidebarTitle: 빠른 시작
description: 오프라인에서 타입 안전한 Python 에이전트를 만들고, 토큰 이벤트를 스트리밍하고, 여러 턴에 걸쳐 스레드 상태를 유지하고, 외부 모델 제공자에 연결합니다.
---

API 키 없이 오프라인에서 첫 **Harness** 에이전트를 만들고 실행합니다. 이어서 여러 턴에 걸쳐 상태를 유지하고, 이벤트를 실시간으로 스트리밍하고, 실제 LLM 제공자에 연결합니다.

## 요구 사항

Python 3.13 이상을 사용하는 [`uv`](https://docs.astral.sh/uv/) 프로젝트나 활성화된 가상 환경에 PyPI에서 Harness를 설치합니다.

```bash tab="uv"
uv add a13n-harness
```

```bash tab="pip"
pip install a13n-harness
```

pip로 설치했다면 아래 예제에서 `uv run python app.py` 대신 `python app.py`를 실행합니다.

> [!NOTE]
> 소스에서 실행하려면 Git으로 저장소를 복제하고 워크스페이스를 동기화합니다.
>
> ```bash
> git clone https://github.com/converge-ai-labs/agent-foundation.git
> cd agent-foundation
> uv sync --locked --package a13n-harness
> ```

## 오프라인에서 에이전트를 실행하고 스레드 이어가기

다음 코드를 `app.py`로 저장한 뒤 `uv run python app.py`를 실행합니다.

```python title="app.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
    del messages, info
    yield "Hello from Harness!"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(instructions="You are a helpful assistant."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("First turn")
    second = await executable.run("Second turn", previous_state=first.state)
    assert second.thread_id == first.thread_id and second.run_id != first.run_id
    print(second.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

| 개념                          | 역할                                                                            |
| ----------------------------- | ------------------------------------------------------------------------------- |
| `AgentSpec`                   | 프롬프트, 모델 경로, 제한, 직렬화 가능한 기능을 선언합니다.                     |
| `HarnessBuilder().build(...)` | `AgentSpec`, `output_type`, 기능을 조합해 재사용 가능한 에이전트를 빌드합니다.  |
| `executable.run(...)`         | 논리적 실행 한 건을 수행하고 `HarnessRunResult`를 반환합니다.                   |
| `result.state`                | `previous_state=`로 넘겨 이어서 실행할 수 있는 `HarnessState` 체크포인트입니다. |

## 이벤트 실시간 스트리밍

`async with executable.stream(...) as stream:`을 사용하면 토큰을 수신하는 대로 표시하고, 스트림을 종료할 때 리소스를 정리할 수 있습니다.

```python
from a13n_harness import HarnessEvent, HarnessRunResultEvent
from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

async with executable.stream("Stream a greeting") as stream:
    async for item in stream:
        if isinstance(item, HarnessRunResultEvent):
            item.result.raise_for_status()
        elif isinstance(item, HarnessEvent):
            ev = item.event
            if isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                print(ev.part.content, end="", flush=True)
            elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                print(ev.delta.content_delta, end="", flush=True)
```

## 실제 모델로 전환하고 기능 추가하기

`AgentSpec`에 `model`을 설정하고 빌더 호출에서는 `model=`을 생략합니다. 필요한 [기능](capabilities.md)을 모듈 단위로 추가합니다.

```python
import os
from a13n_harness.capabilities import RuntimeContextCapability, WorkingStateCapability

executable = HarnessBuilder().build(
    AgentSpec(
        model=os.environ["HARNESS_MODEL"],
        instructions="Provide concise, actionable answers.",
    ),
    output_type=str,
    capabilities=(RuntimeContextCapability(), WorkingStateCapability()),
)
```

```bash
export OPENAI_API_KEY="sk-..."
export HARNESS_MODEL="openai-responses:gpt-5"
uv run python app.py
```

## 다음 단계

- [에이전트와 실행](agents-and-runs.md) — `RunBindings`, 실행 중 지시, 제한, 재시도
- [도구와 의존성](tools-and-dependencies.md) — 커스텀 Python 도구와 요청 범위 의존성
- [상태 저장과 재개](state-and-resume.md) — JSON 체크포인트 저장, 스레드 분기, 사람의 개입 후 실행 재개
- [실행 환경](environments.md) — 샌드박스에서 동작하는 파일, 셸, 데스크톱 도구
