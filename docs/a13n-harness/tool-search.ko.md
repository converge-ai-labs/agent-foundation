---
title: 그룹별 ToolSearch
description: 요청 시 도구를 그룹별로 찾는 ToolSearch로 Python 에이전트에서 수백 개의 도구를 사용하면서 스키마를 보존하고 프롬프트 토큰 소비를 줄입니다.
---

에이전트에 수십 개에서 수백 개의 도구를 연결할 때 관련 소스를 도메인별로 묶고 고정 프록시 도구 다섯 개(`discover_tools`, `describe_tool`, `call_tool`, `list_tool_groups`, `list_tools`)를 노출하세요. 모델은 현재 턴에 필요한 스키마만 불러옵니다.

## 도구 세트 그룹화

도메인 이름을 `ToolSearchGroup(source=..., description=...)`에 매핑해 `ToolSearchCapability`에 전달합니다.

```python title="search_demo.py"
import asyncio
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import ProxyToolSearchConfig, ToolSearchCapability, ToolSearchGroup
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import FunctionToolset


def customer_name(customer_id: int) -> str:
    """Look up the display name for a customer ID."""
    return {42: "Ada"}.get(customer_id, "Unknown")


source = FunctionToolset([customer_name], instructions="Use numeric customer IDs.")
proxy = ToolSearchCapability(
    groups={"crm": ToolSearchGroup(source=source, description="Customer records")},
    config=ProxyToolSearchConfig(max_results=10, max_search_bytes=32_768),
)
```

모델은 도구를 검색하고 정의를 확인한 뒤 호출합니다. 정의가 응답에 들어가면 `discover_tools(query="customer_name", detail="full")`로 처음 두 단계를 한 번에 처리할 수 있습니다.

| 제어 도구                         | 용도                                                                                      |
| --------------------------------- | ----------------------------------------------------------------------------------------- |
| `discover_tools`                  | 키워드로 검색합니다(`detail="auto"`, `"summary"`, `"full"` 중 하나, `group`은 선택 사항). |
| `describe_tool`                   | 도구 정의를 확인하거나 JSON 포인터로 값 읽기                                              |
| `call_tool`                       | 일반 검증과 권한 확인을 거쳐 `(group, tool, arguments)`를 호출합니다.                     |
| `list_tool_groups` / `list_tools` | 사용 가능한 도메인을 둘러보고 도구 목록을 페이지 단위로 조회합니다(`next_offset`).        |

`describe_tool(group="crm", tool="customer_name")`을 호출하면 전체 정의(`full`)를 받습니다. 응답이 `max_search_bytes` 또는 20,000자를 초과하면 `index`에 각 항목의 `pointer`가 표시되고 공간이 충분하면 전체 `value`도 포함됩니다. 다음 호출에 `pointer="/parameters_json_schema/properties/customer_id"`처럼 포인터를 넣으면 해당 값(`fragment`)을 읽을 수 있습니다.

RFC 6901 포인터는 도구 정의의 루트에서 시작합니다. `/instructions`와 `/return_schema`는 직접 읽을 수 있습니다. 입력 스키마의 `#/$defs/Options` 참조는 `/parameters_json_schema/$defs/Options`에서 확인합니다. `index`나 긴 문자열(`text`)은 같은 포인터로 `next_offset`을 `offset`에 전달해 `next_offset`이 null이 될 때까지 읽습니다.

그룹화는 스키마를 찾는 방법만 바꿉니다. 실제 호출에는 기존 검증, [관리형 도구 권한](managed-tools.md#select-tool-permissions), 승인, [클라이언트 도구 피드백](client-tools.md)이 그대로 적용됩니다. `CodeAct` 안에서 그룹 도구를 호출할 수 있게 하려면 원본 소스를 `CodeActPolicyToolset`으로 감싸세요([CodeAct](delegation-and-codeact.md#codeact) 참고).

## 실행에 바인딩한 MCP Capability 그룹화

로컬 `MCP`나 `ContextualMCP`(`native=False, local=True`, `defer_loading=True`는 지정하지 않음)를 `ToolSearchGroup(source=...)`에 직접 전달하세요. 도구를 준비하기 전에 실행별 헤더를 해석할 수 있습니다.

```python
from a13n_harness.capabilities import ToolSearchCapability, ToolSearchGroup
from a13n_harness.mcp import ContextualMCP

knowledge = ToolSearchGroup(
    source=ContextualMCP("https://mcp.example.com/mcp", id="knowledge", native=False, local=True),
    description="Search and read the tenant's knowledge base",
)
capabilities = (ToolSearchCapability(groups={"knowledge": knowledge}),)
```

## 호스트 연동

Capability나 플러그인이 에이전트 정의에 이미 연결돼 있다면 `HarnessBuilder().build(..., tool_search=...)` 또는 `AgentDefinition.tool_search`에 `ToolSearchPlan`을 전달하세요. Harness가 선언대로 그룹을 구성합니다.

```python
from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection
from pydantic_ai.capabilities import Capability

customer_tools = Capability(id="customer-tools", tools=[customer_name])
agent = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=model,
    capabilities=(customer_tools,),
    tool_search=ToolSearchPlan(
        groups={
            "crm": ToolSearchSelection(
                "Customer records",
                capabilities=(customer_tools,),  # or plugins=("customer-plugin",)
            )
        }
    ),
)
```

Harness UI에서 같은 구성을 YAML로 선언하려면 [도구 검색 그룹](../a13n-harness-ui/agents-and-subagents.md#tool-search-groups)을 참고하세요.
