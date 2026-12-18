---
title: エージェントと実行
description: Python で再利用可能な ExecutableAgent を構築し、新しい RunBindings でターンを実行・ストリーミングして、進行中の処理への指示、利用上限、復旧を設定します。
---

`AgentSpec` から再利用可能な `ExecutableAgent` を一つ構築します。最終結果を取得するには `run()`、進行中のイベントを受け取るには `stream()` を呼び出します。呼び出しごとに新しい実行が始まり、`previous_state=first.state` を渡せば同じスレッドを継続できます。

## エージェントを構築して実行する

次のオフラインサンプルを `runs.py` として保存し、`uv run python runs.py` を実行します。

```python title="runs.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import (
    AgentSpec,
    HarnessBuilder,
    HarnessEvent,
    HarnessRunResultEvent,
    RunBindings,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turn = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turn}"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt="Answer concisely."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("Draft a plan")
    print(first.output_or_raise())

    async with executable.stream(
        "Review the plan",
        previous_state=first.state,
        bindings=RunBindings.embedded(metadata={"stage": "review"}),
    ) as stream:
        async for item in stream:
            if isinstance(item, HarnessEvent):
                print(f"event {item.sequence}")
            elif isinstance(item, HarnessRunResultEvent):
                print(item.result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

### 構築時に指定する項目

| 入力                               | 設定箇所                                          |
| ---------------------------------- | ------------------------------------------------- |
| プロンプト、モデル ID、設定、予算  | `AgentSpec`                                       |
| 型付きの出力形式                   | `output_type`（または `AgentSpec.output_schema`） |
| モデルのインスタンス               | `model`（`AgentSpec.model=None` を指定）          |
| ツールと各機能の動作               | `capabilities`                                    |
| ミドルウェアとサブエージェント     | `plugins`、`subagents`                            |
| モデル処理の中断時の再試行ポリシー | `model_recovery`                                  |

## 実行して結果を受け取る

通常の成功時の結果は `result.output_or_raise()` で取得できます。ステータスごとに対処するには `result.status` で処理を分岐します。

| ステータス  | 次の手順                                            | 主なフィールド                        |
| ----------- | --------------------------------------------------- | ------------------------------------- |
| `completed` | `output` を使う。継続する場合は `state` を保存する  | `output`、`state`、`usage`            |
| `suspended` | 保留中のツール結果または承認を集めて再開する        | `state`、`deferred`、`suspend_reason` |
| `failed`    | `failure` を確認し、`state` を保持するか決める      | `failure`、任意の `state`             |
| `cancelled` | キャンセルを処理し、途中の `state` があれば確認する | 任意の `state`                        |

履歴全体には `all_messages()`、今回の実行で追加されたメッセージには `new_messages()` を使います。チェックポイントの永続化は[状態と再開](state-and-resume.md)、保留されるツールについては[クライアントツール](client-tools.md)を参照してください。

## イベントをストリーミングする

`executable.stream(...)` は、二種類の項目を順に返します。どちらにも `thread_id`、`run_id`、単調増加する `sequence` が含まれます。

- `HarnessEvent` — エージェントのネイティブイベントと Harness の拡張イベントです。
- `HarnessRunResultEvent` — 実行リソースを閉じた後の最終結果です。

ストリームの読み取りはすべて `async with` の中で行います。イベントを AG-UI に変換するには [Stream Protocol](../a13n-stream-protocol/index.md) を使います。

### 稼働中のストリームを操作する

| 操作                                       | 用途                                                                   |
| ------------------------------------------ | ---------------------------------------------------------------------- |
| `stream.context` / `stream.usage`          | 稼働中の `AgentContext` または現在の利用量を確認する                   |
| `await stream.export_state()`              | 安全に取得できる最新の持ち運び可能なチェックポイントをエクスポートする |
| `await stream.steer(input, input_id=None)` | 実行中に追加の指示をキューに入れる                                     |
| `stream.cancel()`                          | キャンセルを要求する                                                   |
| `stream.result`                            | 終了イベントの到着後に最終結果を読み取る                               |

## 実行ごとに新しいバインディングを渡す

ルート実行、再開した実行、子の実行ごとに、新しい `RunBindings` を作成します。リクエスト単位の依存オブジェクト、実行主体の識別情報、環境への権限、メタデータをここで渡します。

```python
from a13n_harness import HarnessObservationContext

bindings = RunBindings.embedded(
    metadata={"request_kind": "interactive"},
    observation=HarnessObservationContext(
        name="interactive-agent-run",
        labels=("interactive",),
        metadata={"channel": "web"},
    ),
)
result = await executable.run("Summarize the change", bindings=bindings)
```

稼働中のバインディングは、保存する `HarnessState` に含めないでください。環境に入ってから入力を組み立てる必要がある場合は、`input_factory=make_input` を渡します。

## エージェント定義を設定する

### プリセットを読み込んで調整する

YAML のプリセットを読み込み、`with_updates()` で不変の派生版を作成します。

```python
preset = AgentSpec.from_file("research-agent.yaml")
local = preset.with_updates(
    model_settings={"temperature": 0.1, "max_tokens": 8_000},
    toolset_instructions=False,
)
```

- `system_prompt` は静的なプロンプトブロックを設定します。保存した履歴を引き継ぐ後続の実行でも自動的に更新されます。
- `instructions` はリクエストごとの指示を指定します。`toolset_instructions=False` にするとツールセットの自動案内を省略します。

### 利用上限と再試行

```python
from pydantic_ai.usage import UsageLimits

spec = AgentSpec(
    usage_limits=UsageLimits(request_limit=100, total_tokens_limit=200_000),
    retries={"tools": 2, "output": 1},
)
```

- Harness の既定値は、実行ごとにモデルリクエスト `1,000` 件までです。上限をなくすには `UsageLimits(request_limit=None)` を渡します。`run()` に `usage_limits=` を渡すと、定義側の予算全体を置き換えます。
- `AgentSpec.retries` の既定値は、ツールの失敗では `5`、出力の検証失敗では `3` です。
- モデルのストリームが中断された場合の復旧は、`HarnessBuilder().build(...)` に `model_recovery=ModelRecoveryPolicy(...)` を設定します。

### コールドスタート時の履歴保持

最後のモデル応答から 1 時間操作がないと、Harness はすでにモデルが読んだ古いツール結果に含まれる長すぎる文字列を自動で短縮します。読み取った `SKILL.md` は対象外です。`AgentSpec` でこの動作を変更または無効化できます。

```python
from a13n_harness.filters import ColdStartFilterConfiguration

spec = AgentSpec(cold_start_filter=ColdStartFilterConfiguration(idle_seconds=3_600))
disabled = spec.with_updates(cold_start_filter=None)
```

## 関連ガイド

- [モデル](models.md) — モデルの選択、エイリアス、特性、リクエストのアフィニティ
- [利用量と上限](usage-and-limits.md) — トークンの集計とコストの追跡
- [観測](observation.md) — 相関 ID と OpenTelemetry のトレース
- [ホストへの組み込み](hosting.md) — 本番環境での構成と後処理
