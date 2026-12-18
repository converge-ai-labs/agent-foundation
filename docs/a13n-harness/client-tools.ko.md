---
title: 클라이언트 도구
description: Harness에서 외부 클라이언트 도구를 선언하고, 호출 시 실행을 일시 정지한 뒤 호출 측 프런트엔드나 워커의 결과로 스레드를 재개합니다.
---

편집기에서 문서를 열거나 로컬 UI를 조작하거나, 클라이언트가 가진 자격 증명으로 연동 서비스를 호출하는 등 다른 애플리케이션이 담당하는 작업에는 클라이언트 도구를 사용하세요. Harness에는 도구 이름과 JSON Schema를 선언합니다. 모델이 도구를 호출하면 실행이 일시 정지되므로, 호스트가 요청을 클라이언트로 전달하고 받은 결과로 실행을 이어갈 수 있습니다.

같은 프로세스에서 실행하는 Python 함수는 [도구와 의존성](tools-and-dependencies.md), 내장 구조화 질문은 [사람이 개입하는 도구](human-in-the-loop.md)를 참고하세요.

## 오프라인에서 선언하고 일시 정지 및 재개하기

[빠른 시작](getting-started.md) 환경에서 다음 오프라인 예제를 `client_demo.py`로 저장하세요.

```python
import asyncio

from a13n_harness import DeferredToolResume, HarnessBuilder, RunBindings
from a13n_harness.tools import (
    ClientToolDefinition,
    ClientToolsCapability,
    ClientToolsetDefinition,
    ClientToolsSpec,
)
from a13n_harness.tools.client import client_tool_name
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel


async def model_stream(messages, info):
    returns = [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    if returns:
        assert returns[-1].content == {"opened": True}
        yield "The client action finished."
    else:
        yield {
            0: DeltaToolCall(
                name="open_document",
                json_args='{"document_id":"guide"}',
                tool_call_id="external-1",
            )
        }


async def main():
    declaration = ClientToolsetDefinition(
        toolset_id="document-client",
        tools=(
            ClientToolDefinition(
                name="open_document",
                description="Open a document in the client application.",
                parameters_json_schema={
                    "type": "object",
                    "properties": {"document_id": {"type": "string"}},
                    "required": ["document_id"],
                    "additionalProperties": False,
                },
            ),
        ),
    )
    client_tools = ClientToolsCapability(
        spec=ClientToolsSpec(default_toolsets=(declaration,))
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model_stream),
        capabilities=(client_tools,),
    )
    first = await executable.run("Open the guide", bindings=RunBindings.embedded())
    assert first.status == "suspended"
    assert first.state is not None and first.deferred is not None

    requests = first.deferred
    call = requests.calls[0].target_call
    assert client_tool_name(call, requests.metadata.get(call.tool_call_id, {})) == "open_document"
    assert call.args_as_dict() == {"document_id": "guide"}

    results = requests.build_results(calls={call.tool_call_id: {"opened": True}})
    resumed = await executable.run(
        bindings=RunBindings.embedded(),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(requests, results),
    )
    assert resumed.thread_id == first.thread_id and resumed.run_id != first.run_id
    print(resumed.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

`uv run --no-sync python client_demo.py`를 실행하면 `The client action finished.`가 출력됩니다.

1. `ClientToolsCapability`는 로컬 실행 콜백 없이 모델이 볼 수 있는 선언을 등록합니다.
2. `first.deferred.calls`는 아직 처리하지 않은 클라이언트 호출을 `first.state`와 함께 제공합니다. 클라이언트 작업을 실행하기 전에 호스트에서 스키마에 따라 인수를 검증하고, 체크포인트와 보류 호출 묶음을 저장하세요([상태와 재개](state-and-resume.md)).
3. `requests.build_results(...)`는 `tool_call_id`로 결과를 연결합니다. `DeferredToolResume`은 후속 실행을 시작합니다. 클라이언트 측 실패를 보고할 때는 `ToolFailed`를 전달하세요.

```python
from pydantic_ai import ToolFailed

results = requests.build_results(
    calls={call.tool_call_id: ToolFailed("The client could not open the document.")}
)
```

## 도구 정의, 실행별 선택, 한도

정적 선언을 빌드 시 설정하거나, 실행마다 호스트가 선언을 교체할 수 있게 구성합니다.

| 필드 또는 한도               | 값과 동작                                                                                                                                                 |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `default_toolsets`           | 실행 시 재정의할 선언을 전달하지 않으면 사용하는 기본 선언입니다. 기본값은 `()`입니다.                                                                    |
| `allow_run_override`         | 기본값은 `False`입니다. `True`이면 `RunBindings.embedded(client_toolsets=(...,))`가 목록을 교체합니다. `()`는 목록을 비우고 `None`은 기본값을 유지합니다. |
| `permission`                 | `inherit`(기본적으로 `allow`), `allow`, `deny` 중 하나입니다. `ask`/`review`는 지원하지 않으므로 확인은 호스트 흐름에서 처리합니다.                       |
| 도구 세트 수 및 전체 도구 수 | 도구 세트 최대 `32`개, 전체 도구 최대 `128`개입니다. ID는 고유해야 하고 이름은 `[A-Za-z_][A-Za-z0-9_.:-]*`에 맞아야 합니다(`<= 256`자).                   |
| 설명, 지시, JSON             | 설명과 지시는 각각 `16,384`자까지 허용합니다. 객체 `parameters_json_schema`는 `<= 64 KiB`, 이식 가능한 `metadata`는 `<= 16 KiB`입니다.                    |

보류 묶음을 재개할 때는 앞서 실제로 적용됐던 선언을 그대로 다시 전달하세요. 자격 증명, 연결, 확인, 멱등성, 타임아웃은 호스트가 관리하고, 종료 상태가 `suspended`로 나온 다음에만 클라이언트 실행을 시작합니다. 하위 에이전트는 상위 클라이언트 선언을 자동으로 상속하지 않습니다. 응답을 받을 수 없는 호스트는 `RunBindings.deferred_tools_supported=False`를 설정합니다.

## 프록시를 통한 도구 검색

규모가 큰 클라이언트 도구 세트는 [ToolSearch](tool-search.md) 뒤에 묶으면서 전달 경로는 그대로 유지할 수 있습니다.

```python
from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection

search = ToolSearchPlan(
    groups={
        "workspace": ToolSearchSelection(
            "Document actions", capabilities=(client_tools,)
        )
    }
)
executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=model_stream),
    capabilities=(client_tools,),
    tool_search=search,
)
```

모델이 `call_tool`(`{"group": "workspace", "tool": "open_document", "arguments": {"document_id": "guide"}}`)을 호출하면 저장되는 대상 호출 이름은 `workspace__open_document`가 됩니다. 이때도 `client_tool_name(call, requests.metadata.get(call.tool_call_id, {}))`는 `"open_document"`를 반환합니다. 저장된 대상 호출은 그대로 유지하고 성공 결과와 `ToolFailed` 결과 모두를 `call.tool_call_id`로 구분하세요.
