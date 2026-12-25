---
title: MCP ツール
description: Model Context Protocol（MCP）サーバーを Harness のエージェントに接続し、ホストが管理する FastMCP クライアントを再利用します。ContextualMCP で実行ごとに ID ヘッダーを注入できます。
---

エージェントを外部ツールに接続するには、用途に合った MCP Capability を使います。

| 用途                                                                                    | Capability / ヘルパー                                   |
| --------------------------------------------------------------------------------------- | ------------------------------------------------------- |
| 固定 URL、stdio コマンド、プロセス内サーバー、`MCPToolset` のいずれかを使う             | `pydantic_ai.capabilities.MCP`                          |
| HTTP(S) サーバーに、実行ごとに変わる ID やメタデータをヘッダーで渡す                    | `a13n_harness.mcp.ContextualMCP`                        |
| 起動時の再試行に上限を設ける、またはオプションのサーバーを設定する（`on_error="skip"`） | `a13n_harness.mcp.MCPServer`                            |
| プレイグラウンドで、用意されている YAML 設定を使う                                      | [Harness UI の MCP サーバー](../a13n-harness-ui/mcp.md) |

## ホストが管理する FastMCP クライアントを再利用する

コンテキストマネージャーで1つの `Client` を開いたまま、複数の実行（Run）で共有します。クライアントを使う `MCPToolset` は実行ごとに新しく作成し、`RunBindings` で渡します。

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

クライアントを共有する範囲は、同じアイデンティティとヘッダーの組み合わせに限ってください。チェックポイントに保存されるのは会話履歴だけなので、有効な MCP 接続を実行のたびに渡します。

## `MCP` の宣言と実行モード

URL が固定のサーバーを `AgentSpec` で宣言します。あるいは `HarnessBuilder().build(..., capabilities=...)` に `MCP(...)` を渡します。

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

| モード                 | フラグ                     | 動作                                                                                    |
| ---------------------- | -------------------------- | --------------------------------------------------------------------------------------- |
| ローカル（デフォルト） | `native=False, local=None` | Harness が HTTP または stdio 経由で MCP 呼び出しをローカル実行します。                  |
| ローカルのみ           | `native=False, local=True` | ローカル実行を必須にします。`allowed_hosts` を検証するには、このモードが必要です。      |
| 自動                   | `native=True, local=None`  | モデルプロバイダーのネイティブ MCP を優先し、使えない場合はローカル実行に切り替えます。 |
| ネイティブのみ         | `native=True, local=False` | モデルプロバイダー側でリモート MCP サーバーを呼び出すことを必須にします。               |

## `ContextualMCP` で実行ごとのヘッダーを注入する

HTTP(S) サーバーに、実行中の `AgentContext` や `AgentIdentityRef` から得た値をヘッダーで渡すには、`ContextualMCP` を使います。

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

宣言型のセレクターとして、`identity.issuer`、`identity.subject`、`identity.<claim>`、`instance.agent_instance_id`、`instance.parent_agent_instance_id`、`instance.delegation_id`、`instance.actor`、`context.run_id`、`context.thread_id`、`context.metadata.<top-level-key>` を使えます。文字列以外の値は、キーをソートしたコンパクトな JSON にシリアライズされます。

テナント情報や短命なトークンを非同期で取得するなど、独自の処理が必要なら、`(context: AgentContext) -> Mapping[str, str]` の同期または非同期の呼び出し可能オブジェクトを `headers_factory=` に渡します。

Harness プロセスが参照できるディレクトリをサーバーに通知するには、`roots=` に `file://` URI のリストか FastMCP の Roots ハンドラーを渡します。デフォルトの `None` では Roots は無効です。この設定はローカルの MCP クライアントに適用され、モデルプロバイダーのネイティブ MCP にはこれらのパスは渡りません。

## 起動時の障害分離と大規模なツールカタログ

- **オプションのサーバーと初期化の再試行：** `InitializationRetryClient` を使う初期化処理を、`MCPServer(id=..., prepare=..., on_error="skip")` でラップします。初期化時の一時的なエラーは、1秒・2秒のバックオフで最大3回再試行します。`skip` を使うと、失敗したサーバーだけをその実行から外し、ほかのツールは使い続けられます。`MCPServer` に `defer_loading=True` を設定すると、モデルが `load_capability` で必要に応じてサーバーのツールを読み込めます。
- **ツール検索：** ツールが多いサーバーでは、ローカルの `MCP` または `ContextualMCP` インスタンスを [ToolSearchGroup のソース](tool-search.md#group-a-run-bound-mcp-capability)に直接渡します（`native=False, local=True`）。実行ごとのヘッダーを維持しながら、スキーマを必要になった時点で読み込めます。

## サーバーが返す指示の権限レベル

エージェントに追加する前に、`MCP`、`ContextualMCP`、`MCPServer` の Capability に対して `.with_authority("operator")`、`.with_authority("user")`、`.with_authority("none")` のいずれかを呼び出します。たとえば `MCP(...).with_authority("none")` を使うと、サーバーの初期化テキストを参考データとして渡せます。

| 権限レベル               | サーバーの指示をモデルに渡す方法                                                                                |
| ------------------------ | --------------------------------------------------------------------------------------------------------------- |
| `operator`（デフォルト） | 直接接続ではシステム指示として、遅延読み込みする Tool Search グループではツール検出結果のデータとして渡します。 |
| `user`                   | システム指示より優先度の低い、ユーザーレベルのコンテキストとして渡します。                                      |
| `none`                   | 指示としての権限を持たない参考データとして渡します。                                                            |

`user` または `none` の場合、モデルはツールカタログをデータとして読み取り、ローカルの定義ゲート（Definition Gate）を通じてツールを呼び出します。呼び出し先ツールの識別子と実行権限は変わりません。プロバイダーのネイティブ MCP、明示的な Proxy Tool Search グループ、Live セッションを使う場合は `operator` が必要です。 ゲート経由で呼び出しが成功すると、`tool_calls_limit` の上限に 2 件分として数えられます。承認時に元の引数は変更できません。
