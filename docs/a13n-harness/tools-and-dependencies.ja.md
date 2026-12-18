---
title: ツールと依存関係
description: 型付きの Python 関数を Capability にツールとして登録し、RunContext[AgentContext] を参照して、実行ごとのアプリケーションサービスを安全にバインドします。
---

型付きの Python 関数や非同期コルーチンをモデルに公開するには、`Capability` に登録し、`HarnessBuilder().build(...)` に渡します。Pydantic AI が JSON Schema を作成して引数を検証し、Harness が出力の上限と実行のライフサイクルを管理します。

## 関数ツールをオフラインで実行する

次の単体で動作するサンプルを `tools_example.py` として保存し、`uv run python tools_example.py` を実行します。

```python title="tools_example.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelMessage, ToolReturnPart
from pydantic_ai.models.function import (
    AgentInfo,
    DeltaToolCall,
    DeltaToolCalls,
    FunctionModel,
)


def double(value: int) -> int:
    """Return twice the supplied integer."""
    return value * 2


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str | DeltaToolCalls]:
    del info
    results = [
        part.content
        for message in messages
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == "double"
    ]
    if results:
        yield f"Result: {results[-1]}"
    else:
        yield {
            0: DeltaToolCall(
                name="double", json_args='{"value": 4}', tool_call_id="call-double"
            )
        }


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
        capabilities=(Capability(id="math", tools=[double]),),
    )
    result = await executable.run("Double four.")
    print(result.output_or_raise())  # Result: 8


if __name__ == "__main__":
    asyncio.run(main())
```

型アノテーションはモデルに公開するパラメーターを定義し、docstring はツールを呼び出すタイミングを説明します。まとまった数のツールを登録する場合は、`pydantic_ai.toolsets` の `FunctionToolset([...], id="...")` で関数をまとめ、`Capability(toolsets=[...])` に渡します。

## 実行中のコンテキストにアクセスする

ツールが実行の識別情報、環境、プラグイン、状態、またはサイズ制限付きの JSON メタデータを必要とする場合は、最初のパラメーターに `ctx: RunContext[AgentContext]` を宣言します。Harness はモデル用スキーマに公開せず、自動で `ctx` を注入します。

```python
from a13n_harness import AgentContext, RunBindings
from pydantic_ai import RunContext


def request_label(ctx: RunContext[AgentContext]) -> str:
    """Return the application's label for this request."""
    label = ctx.deps.metadata.get("request_label", "unlabeled")
    if not isinstance(label, str):
        raise TypeError("request_label must be a string")
    return label


# Pass per-Run JSON metadata via RunBindings:
# bindings = RunBindings.embedded(metadata={"request_label": "support-triage"})
```

`ctx` はメッセージ、利用量、上限を公開し、`ctx.deps`（`AgentContext`）は `run_id`、`thread_id`、`instance`、`environment`、`plugins`、`state`、`metadata` を公開します。認証情報や稼働中のクライアントは `metadata` や `HarnessState` に含めないでください。

## 稼働中のアプリケーションの依存オブジェクトを渡す

Harness は Pydantic AI の依存型を `AgentContext` に固定しています。独自の `deps_type` は渡さず、実行オブジェクトのライフサイクルに合ったバインド方法を選びます。

| アプリケーションの構成                         | 依存オブジェクトの渡し方                                                                                                                                               |
| ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| リクエストごとに実行オブジェクトを構築         | 認可済みのサービスをツール関数のクロージャーに保持する                                                                                                                 |
| 複数リクエストで一つの実行オブジェクトを再利用 | `AbstractCapability[AgentContext].for_run(ctx)`、または [Harness プラグイン](plugins.md#plugin-lifecycle)の `ctx.deps.plugins.require(...)` で新しいサービスを解決する |
| 組み込みの連携機能を使用                       | 対応する `RunBindings` の型付きフィールド（`environment`、`web`、`document_converter` など）を渡す                                                                     |

単一リクエスト用の実行オブジェクトでは、事前に認可したサービスをクロージャーに保持し、データベーストランザクションは個々のツールクエリに限定します。

```python
from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.capabilities import Capability


async def inspect_inventory(inventory, model):
    async def stock_count(sku: str) -> int:
        """Look up stock for one product in the current authorized inventory."""
        return await inventory.stock_count(sku)

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=model,
        capabilities=(Capability(id="inventory", tools=[stock_count]),),
    )
    return await executable.run("Check stock for SKU-123")
```

## ツールの実行経路、再試行、出力制限

| 操作                                                               | 組み込み方法                                                                                  |
| ------------------------------------------------------------------ | --------------------------------------------------------------------------------------------- |
| 信頼できる Python アプリケーションコードを実行                     | `Capability(tools=[...])` 内の Python 関数                                                    |
| サンドボックスポリシーに従ってファイルを編集、またはコマンドを実行 | [管理対象ツール](managed-tools.md)と[実行環境](environments.md)                               |
| 外部ツールサーバーを呼び出す                                       | [MCP](mcp.md)                                                                                 |
| 人による承認やフロントエンドでの実行を待つ                         | [人の判断を取り入れるツール](human-in-the-loop.md)または[クライアントツール](client-tools.md) |
| Python で複数のツールを組み合わせる                                | [委任と CodeAct](delegation-and-codeact.md)                                                   |

引数の検証に失敗すると、`AgentSpec.retries` の上限まで、構造化された再試行用メッセージをモデルに返します。冪等でない変更を繰り返す前には、外部状態を確認してください。大きすぎるツール出力は、モデルの履歴に入る前に自動で制限されます。
