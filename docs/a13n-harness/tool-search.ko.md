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

실행 시 모델은 세 단계로 도구를 사용합니다. `detail="full"`을 지정하면 검색과 상세 조회를 한 호출로 합칠 수 있습니다.

| 제어 도구                         | 용도                                                                                      |
| --------------------------------- | ----------------------------------------------------------------------------------------- |
| `discover_tools`                  | 키워드로 검색합니다(`detail="auto"`, `"summary"`, `"full"` 중 하나, `group`은 선택 사항). |
| `describe_tool`                   | 도구 입력 또는 개별 필드의 JSON 스키마 확인                                               |
| `call_tool`                       | 일반 검증과 권한 확인을 거쳐 `(group, tool, arguments)`를 호출합니다.                     |
| `list_tool_groups` / `list_tools` | 사용 가능한 도메인을 둘러보고 도구 목록을 페이지 단위로 조회합니다(`next_offset`).        |

정확한 이름으로 `describe_tool(group="crm", tool="lookup")`을 호출합니다. 기본값인 `detail="auto"`는 작은 정의를 전체로 반환합니다. 입력이 크면 `required`와 `fields`를 확인한 후 `expand` 또는 `variants`의 경로를 `path`로 전달합니다. `options.max_usage`처럼 이미 아는 경로는 바로 지정할 수 있습니다. 요약은 `detail="summary"`, 바이트 제한 내의 전체 스키마는 `detail="full"`을 사용합니다.

Pydantic 객체 필드에 `json_schema_extra={"x-a13n-discovery": "expand"}`를 지정하면 하위 필드를 우선 표시하고, `"collapse"`를 지정하면 경로를 표시합니다. 생략하면 자동으로 선택합니다. 이 설정은 요약에만 적용됩니다.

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
