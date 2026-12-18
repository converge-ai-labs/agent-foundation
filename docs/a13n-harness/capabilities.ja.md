---
title: Capability
description: ファイルツール、Web 検索、シェルの審査、作業状態、ループ検出、独自の機能を Capability として Harness で組み合わせます。
---

**Capability** は、ツール、指示、コンテキスト、メモリ、ライフサイクルフックなどの機能をエージェントに追加します。実行オブジェクトの構築時に Capability を組み合わせ、リクエスト単位のクライアントは `RunBindings` で渡します。

## 独自の Capability を追加する

`capability_demo.py` として保存し、`uv run python capability_demo.py` を実行します。

```python title="capability_demo.py"
import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

from a13n_harness import AgentContext, AgentSpec, HarnessBuilder, RunBindings
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


@dataclass(kw_only=True)
class PolicyInstructionsCapability(AbstractCapability[AgentContext]):
    instructions: str
    id: str | None = "policy-instructions"

    @classmethod
    def get_serialization_name(cls) -> str:
        return "policy_instructions"

    def get_instructions(self) -> str:
        return self.instructions


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del messages, info
    yield "Capability instructions received."


executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=respond),
    capabilities=(PolicyInstructionsCapability(instructions="Explain assumptions."),),
)


async def main() -> None:
    result = await executable.run("Check the setup.", bindings=RunBindings.embedded())
    print(result.output_or_raise())


asyncio.run(main())
```

## Capability を追加する場所

| 追加元                          | 指定方法                                                                 |
| ------------------------------- | ------------------------------------------------------------------------ |
| Python アプリケーション         | `HarnessBuilder.build(..., capabilities=...)`                            |
| 持ち運び可能な `AgentSpec`      | `AgentSpec.capabilities`（シリアライズされた組み込み Capability の仕様） |
| 有効化された Harness プラグイン | `plugin.get_capabilities()` からインスタンスを返す                       |
| 実行ごとの MCP                  | `RunBindings.capabilities`（MCP の構成）                                 |

`web`、`document_converter`、`skill_selection`、`task_state` などの機能用クライアントは、`RunBindings` の専用の型付きフィールドに渡します。

## 組み込みの Capability

| 分類                   | Capability                                                                      | ガイド                                             |
| ---------------------- | ------------------------------------------------------------------------------- | -------------------------------------------------- |
| 環境とファイル         | `DynamicEnvironmentCapability`、`FileContextCapability`                         | [実行環境](environments.md)                        |
| コンテキストと作業状態 | `RuntimeContextCapability`、`WorkingStateCapability`、`CompactionCapability`    | [コンテキストと作業状態](context.md)               |
| 委任と CodeAct         | `SubagentCapability`、`CodeActCapability`                                       | [委任と CodeAct](delegation-and-codeact.md)        |
| スキルとメモリ         | `SkillsCapability`、`FileMemoryCapability`、`RecordMemoryCapability`            | [スキル](skills.md)、[メモリ](memory.md)           |
| Web と MCP             | `WebCapability`、`ToolSearchCapability`                                         | [MCP](mcp.md)、[ツール検索](tool-search.md)        |
| 安全対策と制御         | `LoopDetectionCapability`、`ShellReviewCapability`、`UserInteractionCapability` | [人の判断を取り入れるツール](human-in-the-loop.md) |

## 操作の繰り返しを検出する

ツール呼び出しの反復、同じ結果、交互に現れるパターン、テキストの反復を検出するには `LoopDetectionCapability` を追加します。

- `action="nudge"`（既定値）: モデルに別の方法を試すよう促します。
- `action="error"`: ループを検出した時点で実行を失敗させます。
- ポーリングなど必要なループには、しきい値を引き上げるか、`repeated_call_threshold=None` / `repeated_result_threshold=None` を設定します。

## オブジェクトストアで元のメディアを再利用する

オブジェクトストアを追加すると、大きなツール出力やバイナリメディアを一度だけ保存し、以後のターンには短い参照を渡せます。会話履歴に同じ base64 データを繰り返し含めずに済みます。

### オブジェクト参照による転送

`object_ref_tools` のマッチルール（ツール名の完全一致または `*` ワイルドカード）で、オブジェクト参照による転送を有効にするツールを選びます。Harness は権限と承認を確認した後、実行時にオブジェクト参照を base64 文字列に戻します。履歴と承認カードに大きなペイロードを含めずに済みます。

ホスト側での設定は [Harness UI](../a13n-harness-ui/configuration.md#object-store) と [Service](../a13n-service/agent-configuration.md#reuse-media-between-tools) を参照してください。
