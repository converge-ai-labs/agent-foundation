---
title: ToolSearch でツールをグループ化する
description: ToolSearch を使って数百のツールを領域別に整理し、スキーマを保ったまま必要なときに検索することで、プロンプトのトークン消費を抑えます。
---

エージェントが数十から数百のツールに接続する場合は、関連するソースを領域別にまとめ、五つの共通操作（`discover_tools`、`describe_tool`、`call_tool`、`list_tool_groups`、`list_tools`）を公開します。モデルは現在のターンに必要なスキーマだけを読み込みます。

## Toolset をグループ化する

領域名と `ToolSearchGroup(source=..., description=...)` の対応を `ToolSearchCapability` に渡します。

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

実行時、モデルはまず検索し、次にスキーマを取得して、最後に呼び出します。`detail="full"` なら検索とスキーマ取得を一度に行えます。

| 操作用ツール                      | 用途                                                                                   |
| --------------------------------- | -------------------------------------------------------------------------------------- |
| `discover_tools`                  | キーワード検索。`detail="auto"`、`"summary"`、`"full"` と、任意の `group` を指定できる |
| `describe_tool`                   | 入力の概要または個別フィールドの JSON Schema を取得する                                |
| `call_tool`                       | `(group, tool, arguments)` で対象を呼び出す。通常どおり検証と権限チェックを行う        |
| `list_tool_groups` / `list_tools` | 利用可能な領域を参照し、所属ツールを `next_offset` でページ分けして取得する            |

正確な名前で `describe_tool(group="crm", tool="lookup")` を呼び出します。既定の `detail="auto"` では小さな定義をすべて返します。入力が大きい場合は `required` と `fields` を確認し、`expand` または `variants` にあるパスを `path` に渡します。`options.max_usage` などの既知のパスは直接指定できます。概要には `detail="summary"`、バイト数の上限内で完全なスキーマを取得するには `detail="full"` を使います。

Pydantic のオブジェクトフィールドに `json_schema_extra={"x-a13n-discovery": "expand"}` を指定すると子フィールドが優先され、`"collapse"` ではパスが表示されます。省略すると自動で選択します。この設定は概要にのみ適用されます。

グループ化が変えるのはスキーマの検出方法だけです。呼び出しには従来どおり検証、[管理対象ツールの権限](managed-tools.md#select-tool-permissions)、承認、[クライアントツールのフィードバック](client-tools.md)が適用されます。`CodeAct` 内でグループ化したツールを呼び出すには、元のソースを `CodeActPolicyToolset` でラップします。[CodeAct](delegation-and-codeact.md#codeact)を参照してください。

## 実行ごとの MCP Capability をグループ化する

ローカルの `MCP` または `ContextualMCP`（`native=False, local=True` を指定し、`defer_loading=True` は指定しない）を `ToolSearchGroup(source=...)` に直接渡します。こうするとツールの準備前に、実行ごとのヘッダーが解決されます。

```python
from a13n_harness.capabilities import ToolSearchCapability, ToolSearchGroup
from a13n_harness.mcp import ContextualMCP

knowledge = ToolSearchGroup(
    source=ContextualMCP("https://mcp.example.com/mcp", id="knowledge", native=False, local=True),
    description="Search and read the tenant's knowledge base",
)
capabilities = (ToolSearchCapability(groups={"knowledge": knowledge}),)
```

## ホストへの組み込み

Capability やプラグインをすでにエージェント定義に追加している場合は、`HarnessBuilder().build(..., tool_search=...)` または `AgentDefinition.tool_search` に `ToolSearchPlan` を渡して、Harness で宣言的にグループ化できます。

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

Harness UI で同等の設定を YAML に記述する方法は、[ツール検索グループ](../a13n-harness-ui/agents-and-subagents.md#tool-search-groups)を参照してください。
