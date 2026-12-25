---
title: MCP 도구
description: Model Context Protocol(MCP) 서버를 Harness 에이전트에 연결하고, 호스트가 관리하는 FastMCP 클라이언트를 재사용하고, ContextualMCP로 실행별 신원 헤더를 주입합니다.
---

MCP 기능을 사용하면 에이전트를 외부 도구에 연결할 수 있습니다.

| 필요한 구성                                                                 | 기능 또는 헬퍼                                     |
| --------------------------------------------------------------------------- | -------------------------------------------------- |
| 고정 URL, stdio 명령, 프로세스 내부 서버 또는 `MCPToolset`                  | `pydantic_ai.capabilities.MCP`                     |
| 실행별 신원이나 메타데이터 헤더가 필요한 HTTP(S) 서버                       | `a13n_harness.mcp.ContextualMCP`                   |
| 초기화 재시도 횟수 제한 또는 실패 시 건너뛸 수 있는 서버(`on_error="skip"`) | `a13n_harness.mcp.MCPServer`                       |
| 대화형 워크벤치에서 바로 쓸 수 있는 YAML 설정                               | [Harness UI의 MCP 서버](../a13n-harness-ui/mcp.md) |

## 호스트가 관리하는 FastMCP 클라이언트 재사용

컨텍스트에 진입한 `Client` 하나를 여러 실행에 걸쳐 열어 둡니다. 각 실행에서는 해당 클라이언트를 감싼 새 `MCPToolset`을 `RunBindings`로 전달합니다.

```python title="mcp_demo.py"
import asyncio
from fastmcp import Client, FastMCP
from pydantic_ai.capabilities import MCP
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings

server = FastMCP("calculator")


@server.tool
def add(a: int, b: int) -> int:
    return a + b


async def respond(messages, info: AgentInfo):
    if isinstance(messages[-1], ModelRequest):
        for part in messages[-1].parts:
            if isinstance(part, ToolReturnPart):
                yield f"Result: {part.content}"
                return
    yield {0: DeltaToolCall(name=info.function_tools[0].name, json_args='{"a": 3, "b": 5}')}


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=respond)
    )
    async with Client(server, mode="auto") as client:
        for prompt in ("Add 3 and 5", "Add them again"):
            projection = MCPToolset(client, id="calculator")
            bindings = RunBindings.embedded(capabilities=(MCP(id="calculator", local=projection),))
            result = await executable.run(prompt, bindings=bindings)
            print(result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

공유 클라이언트는 동일한 신원과 헤더 조합에서만 재사용합니다. 체크포인트에는 대화 기록만 저장되므로, 각 실행에 활성 MCP 연결을 전달합니다.

## 선언형 `MCP`와 실행 모드

고정 URL의 서버는 `AgentSpec`에 선언하거나 `MCP(...)`를 `HarnessBuilder().build(..., capabilities=...)`로 전달합니다.

```python
from a13n_harness import AgentSpec

agent_spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "url": "https://mcp.example.com/mcp",
            "id": "knowledge",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

| 모드          | 플래그                     | 동작                                                                                   |
| ------------- | -------------------------- | -------------------------------------------------------------------------------------- |
| 로컬 기본값   | `native=False, local=None` | Harness에서 HTTP 또는 stdio를 통해 MCP 호출을 실행합니다.                              |
| 로컬 전용     | `native=False, local=True` | 로컬 실행을 강제합니다. `allowed_hosts`를 검사하려면 이 모드가 필요합니다.             |
| 자동          | `native=True, local=None`  | 모델 제공자의 네이티브 MCP를 우선 사용하고, 사용할 수 없으면 로컬 실행으로 전환합니다. |
| 네이티브 전용 | `native=True, local=False` | 모델 제공자가 원격 MCP 서버로 호출을 실행하도록 강제합니다.                            |

## `ContextualMCP`로 실행별 헤더 주입하기

HTTP(S) 서버에 전달할 헤더를 현재 실행의 `AgentContext` 또는 `AgentIdentityRef`에서 가져오려면 `ContextualMCP`를 사용합니다.

```python
from a13n_harness.mcp import (
    ContextualMCP,
    MCPContextHeaderBinding,
    MCPContextHeaders,
    MCPContextHeadersConfig,
)

mcp = ContextualMCP(
    "https://mcp.example.com/mcp",
    id="knowledge",
    native=False,
    local=True,
    headers={"X-Application": "support"},
    headers_factory=MCPContextHeaders(
        MCPContextHeadersConfig(
            headers={
                "X-Run-ID": MCPContextHeaderBinding("context.run_id"),
                "X-Thread-ID": MCPContextHeaderBinding("context.thread_id"),
                "X-User-ID": MCPContextHeaderBinding("identity.user_id"),
                "X-Request-Context": MCPContextHeaderBinding(
                    "context.metadata.request_context", required=False
                ),
            }
        )
    ),
)
```

다음 선언형 셀렉터를 지원합니다. `identity.issuer`, `identity.subject`, `identity.<claim>`, `instance.agent_instance_id`, `instance.parent_agent_instance_id`, `instance.delegation_id`, `instance.actor`, `context.run_id`, `context.thread_id`, `context.metadata.<top-level-key>`입니다. 문자열이 아닌 값은 키를 정렬하고 불필요한 공백을 제거한 JSON으로 직렬화합니다.

비동기 테넌트 조회나 단기 토큰 조회에 자체 로직을 적용하려면 `headers_factory=`에 `(context: AgentContext) -> Mapping[str, str]` 형태의 동기 또는 비동기 호출 가능 객체를 전달합니다.

Harness 프로세스에서 접근할 수 있는 디렉터리를 서버에 알리려면 `roots=`에 `file://` URI 목록이나 FastMCP Roots 핸들러를 전달합니다. 기본값(`None`)은 Roots를 비활성화합니다. 이 옵션은 로컬 MCP 클라이언트에만 적용되며, 모델 제공자의 네이티브 MCP에는 경로가 전달되지 않습니다.

## 초기화 실패 격리와 대규모 도구 카탈로그

- **선택적 서버와 초기화 재시도:** `InitializationRetryClient`를 사용한 초기화 로직을 `MCPServer(id=..., prepare=..., on_error="skip")`로 감쌉니다. 일시적인 초기화 오류는 1초, 2초의 백오프로 최대 3회 재시도합니다. `skip`을 사용하면 실패한 서버만 해당 실행에서 제외하고 다른 도구는 계속 사용할 수 있습니다. `MCPServer`에 `defer_loading=True`를 설정하면 모델이 `load_capability`를 통해 필요할 때 서버의 도구를 불러옵니다.
- **도구 검색:** 도구가 많은 서버는 로컬 `MCP` 또는 `ContextualMCP` 인스턴스(`native=False, local=True`)를 [ToolSearchGroup 소스](tool-search.md#group-a-run-bound-mcp-capability)로 직접 전달합니다. 실행별 헤더를 유지하면서 필요한 스키마만 불러올 수 있습니다.

## 서버 지시문의 권한 수준

`MCP`, `ContextualMCP`, `MCPServer` 기능을 에이전트에 추가하기 전에 `.with_authority("operator")`, `.with_authority("user")`, `.with_authority("none")` 중 하나를 호출합니다. 예를 들어 `MCP(...).with_authority("none")`을 사용하면 서버의 초기화 텍스트를 참고 데이터로 전달합니다.

| 권한 수준          | 모델이 서버 지시문을 받는 방식                                                                     |
| ------------------ | -------------------------------------------------------------------------------------------------- |
| `operator`(기본값) | 직접 연결에서는 시스템 지시문으로, 로딩을 지연한 도구 검색 그룹에서는 탐색 결과 데이터로 받습니다. |
| `user`             | 시스템 지시문보다 우선순위가 낮은 사용자 수준 컨텍스트로 받습니다.                                 |
| `none`             | 지시 권한이 없는 참고 데이터로 받습니다.                                                           |

`user` 또는 `none`을 사용하면 모델은 도구 카탈로그를 데이터로 읽고 로컬 정의 게이트(Definition Gate)를 통해 도구를 호출합니다. 대상 도구의 식별자와 실행 권한은 그대로 유지됩니다. 제공자 네이티브 MCP, 명시적인 Proxy Tool Search 그룹, Live 세션에는 `operator`가 필요합니다. 게이트를 거쳐 성공한 호출은 `tool_calls_limit`에서 두 건으로 계산됩니다. 승인할 때 원래 인수를 바꿀 수 없습니다.
