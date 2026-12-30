---
title: 分组工具搜索（ToolSearch）
description: 通过按需分组 ToolSearch 发现机制让 Python 智能体轻松扩展至数百个工具，显著降低提示词 Token 开销并完整保留参数 Schema。
---

当智能体接入数十甚至上百个工具时，可按业务领域将相关工具源隐藏在五个固定代理控制工具（`discover_tools`、`describe_tool`、`call_tool`、`list_tool_groups`、`list_tools`）之后，使模型仅按当前轮次需要加载对应 Schema。

[分组工具搜索基准测试](https://a13n.dev/blog/zh-CN/grouped-tool-search/)以 2,000 个工具为例，比较了提示词大小和工具发现的往返次数。

## 为工具集分组

将领域名到 `ToolSearchGroup(source=..., description=...)` 的映射传给 `ToolSearchCapability`：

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

模型先搜索工具，再查看定义，最后调用工具。定义较小时，`discover_tools(query="customer_name", detail="full")` 可合并前两步：

| 控制工具                          | 用途                                                                 |
| --------------------------------- | -------------------------------------------------------------------- |
| `discover_tools`                  | 关键词搜索（`detail="auto"`、`"summary"` 或 `"full"`；可选 `group`） |
| `describe_tool`                   | 查看工具定义，或用 JSON 指针读取指定内容                             |
| `call_tool`                       | 按 `(group, tool, arguments)` 调用目标工具并执行正常校验与权限检查   |
| `list_tool_groups` / `list_tools` | 浏览可用领域并按 `next_offset` 分页枚举成员工具                      |

调用 `describe_tool(group="crm", tool="customer_name")` 可获取完整定义（`full`）。如果结果超过 `max_search_bytes` 或 20,000 个字符，工具会返回索引（`index`），列出每个子项的 `pointer`，并尽量附上完整的 `value`。再次调用时传入索引中的指针，例如 `pointer="/parameters_json_schema/properties/customer_id"`，即可读取该字段的定义（`fragment`）。

RFC 6901 指针从工具定义的根节点开始。可直接读取 `/instructions` 或 `/return_schema`。如果输入参数引用了 `#/$defs/Options`，请读取 `/parameters_json_schema/$defs/Options`。索引或长文本（`text`）有多页时，保持指针不变，把 `next_offset` 作为下一次调用的 `offset`，直到 `next_offset` 为 null。

分组仅改变 Schema 发现方式——调用仍完整经过参数校验、[受管工具权限](managed-tools.md#select-tool-permissions)、人工审批与[客户端工具反馈](client-tools.md)。如需在 `CodeAct` 中调用分组工具，请用 `CodeActPolicyToolset` 包装底层工具源（见 [CodeAct](delegation-and-codeact.md#codeact)）。

## 分组绑定运行的 MCP 能力

将本地 `MCP` 或 `ContextualMCP`（`native=False, local=True`，且不设 `defer_loading=True`）直接作为 `ToolSearchGroup(source=...)` 传入，即可在准备工具前保留按次请求头解析：

```python
from a13n_harness.capabilities import ToolSearchCapability, ToolSearchGroup
from a13n_harness.mcp import ContextualMCP

knowledge = ToolSearchGroup(
    source=ContextualMCP("https://mcp.example.com/mcp", id="knowledge", native=False, local=True),
    description="Search and read the tenant's knowledge base",
)
capabilities = (ToolSearchCapability(groups={"knowledge": knowledge}),)
```

## 宿主集成

如果智能体定义已经挂载了能力或插件，可在 `HarnessBuilder().build(..., tool_search=...)` 或 `AgentDefinition.tool_search` 中传入 `ToolSearchPlan`，由 Harness 按声明分组：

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
                capabilities=(customer_tools,),  # 或 plugins=("customer-plugin",)
            )
        }
    ),
)
```

Harness UI 的声明式 YAML 配置方式见[工具搜索分组](../a13n-harness-ui/agents-and-subagents.md#tool-search-groups)。
