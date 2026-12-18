---
title: クライアント側のツール
description: Harness で外部クライアントのツールを宣言し、呼び出されたら実行を一時停止し、フロントエンドやワーカーが返した結果でスレッドを再開します。
---

エディターでドキュメントを開く、ローカルの UI を操作する、クライアントが保持する認証情報で連携先を呼び出すなど、別のアプリケーションが担当する操作にはクライアントツールを使います。ツールの名前と JSON Schema を Harness で宣言します。モデルがツールを呼び出すと実行が一時停止するので、ホストはクライアントにリクエストを届け、戻った結果を使って再開できます。

同じプロセス内の Python 関数には[ツールと依存関係](tools-and-dependencies.md)を使います。組み込みの構造化された質問には、[人の判断を取り入れるツール](human-in-the-loop.md)を使います。

## 宣言、一時停止、再開をオフラインで試す

[クイックスタート](getting-started.md)の環境に、次のオフラインサンプルを `client_demo.py` として保存します。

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

`uv run --no-sync python client_demo.py` を実行すると、`The client action finished.` と表示されます。

1. `ClientToolsCapability` は、ローカルの実行コールバックを設定せずに、モデル向けのツール宣言を登録します。
2. `first.deferred.calls` で保留中のクライアント呼び出しを、`first.state` でその時点の状態を取得できます。クライアント側で操作を実行する前に、ホストで引数をスキーマに照らして検証し、チェックポイントと保留中の一括呼び出しを永続化します。[状態と再開](state-and-resume.md)を参照してください。
3. `requests.build_results(...)` は `tool_call_id` で結果を対応付け、`DeferredToolResume` は継続実行を開始します。クライアント側の失敗を報告するには `ToolFailed` を渡します。

```python
from pydantic_ai import ToolFailed

results = requests.build_results(
    calls={call.tool_call_id: ToolFailed("The client could not open the document.")}
)
```

## 宣言、実行ごとの選択、上限

構築時に静的な宣言を設定するか、実行ごとにホストで置き換えます。

| フィールド・制約             | 値・動作                                                                                                                                 |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `default_toolsets`           | 実行時の上書きがないときに使う宣言。既定値は `()`                                                                                        |
| `allow_run_override`         | 既定は `False`。`True` の場合、`RunBindings.embedded(client_toolsets=(...,))` で一覧を置き換える（`()` は空にし、`None` は既定値を維持） |
| `permission`                 | `inherit`（既定では `allow` に解決）、`allow`、`deny`。`ask`、`review` は未対応。確認が必要な場合はホストのワークフローで行う            |
| ツールセット数・ツールの総数 | 最大 `32` セット、合計 `128` ツール。一意の ID と、`[A-Za-z_][A-Za-z0-9_.:-]*` に一致する名前（`<= 256` 文字）                           |
| 説明・指示・JSON             | 説明と指示は各 `16,384` 文字まで。オブジェクト形式の `parameters_json_schema` は `<= 64 KiB`、持ち運び可能な `metadata` は `<= 16 KiB`   |

保留中の一括呼び出しを再開するときは、実際に適用された宣言と同じものを改めて渡してください。認証情報、稼働中の接続、確認、冪等性、タイムアウトはホスト側で管理し、終了結果が `suspended` になってからクライアントで実行します。子エージェントは親のクライアント宣言を自動では引き継ぎません。フィードバックを収集できないホストでは、`RunBindings.deferred_tools_supported=False` を設定します。

## プロキシ経由でツールを検索する

大規模なクライアントツールセットは、リクエストの配送経路を変えずに [ToolSearch](tool-search.md) でグループ化できます。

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

モデルが `call_tool`（`{"group": "workspace", "tool": "open_document", "arguments": {"document_id": "guide"}}`）を呼び出すと、保存される呼び出し先の名前は `workspace__open_document` になります。一方、`client_tool_name(call, requests.metadata.get(call.tool_call_id, {}))` は引き続き `"open_document"` を返します。保存済みの呼び出し先は変更せず、成功時の値も `ToolFailed` の結果も `call.tool_call_id` をキーにしてください。
