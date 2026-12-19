---
title: Harness 애플리케이션 테스트
sidebarTitle: 테스트
description: FunctionModel과 TestModel, 3단계 실행 환경 검증으로 Harness 에이전트의 빠르고 결정적인 단위·통합 테스트를 작성합니다.
---

답변 반환, 저장한 스레드 복원, 스트림 소비를 각각 확인하는 빠른 오프라인 테스트 세 개로 시작하세요. 이후 도구, 실행 환경, 플러그인별 테스트를 추가합니다. 결정적 모델을 사용하면 네트워크 자격 증명 없이도 테스트를 재현할 수 있습니다.

## `FunctionModel`로 핵심 오프라인 테스트 작성

개발 의존성을 설치(`uv sync --locked --package a13n-harness --group dev`)하고 `test_agent.py`를 저장한 뒤 `uv run python -m pytest -q test_agent.py`를 실행하세요.

```python title="test_agent.py"
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent, HarnessState
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turns = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turns}"


def build_agent():
    return HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )


async def test_agent_returns_expected_output() -> None:
    result = await build_agent().run("First turn")
    assert result.output_or_raise() == "turn-1"
    assert result.state is not None


async def test_saved_state_resumes_a_rebuilt_agent(tmp_path: Path) -> None:
    first = await build_agent().run("First turn")
    assert first.state is not None
    checkpoint = tmp_path / "thread.json"
    checkpoint.write_text(first.state.model_dump_json(), encoding="utf-8")

    restored = HarnessState.model_validate_json(checkpoint.read_text(encoding="utf-8"))
    second = await build_agent().run("Second turn", previous_state=restored)

    assert second.output_or_raise() == "turn-2"
    assert second.thread_id == first.thread_id and second.run_id != first.run_id


async def test_stream_delivers_a_terminal_result() -> None:
    terminal = None
    async with build_agent().stream("First turn") as stream:
        async for item in stream:
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None and terminal.output_or_raise() == "turn-1"
```

Harness는 모델 요청을 스트리밍하므로 항상 `FunctionModel(stream_function=...)`을 전달하세요. [도구와 의존성](tools-and-dependencies.md)의 예제처럼 `str` 조각이나 `DeltaToolCalls`를 생성합니다. 실패하거나 취소한 턴이 마지막으로 커밋한 체크포인트를 보존하도록 호스트의 실제 저장·불러오기 로직도 테스트하세요. `async with executable.stream(...)`에서 소비자가 일찍 종료하는 경우도 검증합니다.

## Capability, 프롬프트 접두부, 바인딩 검증

- **프롬프트 접두부 안정성:** Capability가 모델 메시지를 변환한다면 도구 호출과 최종 답변으로 이어지는 다단계 테스트를 실행하세요. 첫 번째 요청의 메시지 전체가 두 번째 요청에서 같은 길이의 접두부와 일치하고 정본 기록에도 남는지 단언합니다. 그래야 제공자의 프롬프트 캐시가 유지됩니다.
- **정의와 실행 권한:** 정적 지시와 도구는 실행 객체에 빌드하고, 요청별 협력 객체는 새 `RunBindings`로 공급하세요([도구와 의존성](tools-and-dependencies.md#supply-a-live-application-dependency)). 모델에 노출되는 스키마와 정책으로 거부되는 경로를 모두 검증합니다.
- **설치된 플러그인:** 패키지를 설치한 격리 가상 환경에서 진입점 검색을 테스트하세요([`examples/plugins`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins) 참고).

## 실행 환경을 세 단계로 검증하고 스모크 테스트 유지

대상 규약을 검증할 수 있는 가장 가벼운 실행 환경 단계를 선택하세요.

| 수준        | 준비                                                 | 확인 사항                       |
| ----------- | ---------------------------------------------------- | ------------------------------- |
| 단위 테스트 | 타입이 지정된 실행 환경 포트나 협력 객체의 가짜 구현 | 인수, 반환값, 정책, 오류        |
| 로컬 통합   | `tmp_path`를 쓰는 Direct Local                       | 실제 파일·프로세스 작업 및 정리 |
| 격리 통합   | 로컬 Envd 데몬(`make local-envd-test`)               | EIP 협상, 격리, 생명주기, 복구  |

데몬 테스트와 실제 제공자 스모크 테스트 하나(타입이 지정된 출력 스키마와 불변 조건 검증)는 기본 오프라인 테스트와 분리해 필요할 때 실행하세요. 전체 예제는 [`examples/agent-app/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app/tests)와 [`packages/a13n-harness/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/packages/a13n-harness/tests)에 있습니다.
