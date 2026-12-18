---
title: ホストアプリケーションへの組み込み
description: チェックポイントの永続化、ツール実行の保持、実行ごとの権限設定、イベント配信を備えたマルチテナントの Python ホストに Harness を組み込む方法です。
---

**ホスト**は Harness を組み込むアプリケーションです。信頼できるエージェント定義を再構築し、`RunBindings` で実行ごとの認証情報と環境ソースを渡し、イベントを配信して、採用した `HarnessState` のチェックポイントを永続化します。一通り動く実装は [`examples/agent-app`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app) を参照してください。

```mermaid
sequenceDiagram
    participant Client as クライアント
    participant Host as ホスト
    participant Harness
    Client->>Host: 入力を送信
    Host->>Harness: stream(input, previous_state, 新しい RunBindings)
    Harness-->>Host: HarnessEvent ...、最後に HarnessRunResultEvent
    Host->>Host: ステータスを確認して状態をアトミックに保存
    Host-->>Client: 保存済みの結果を通知
```

## 信頼できる定義を再構築する

シリアライズ可能な設定とリビジョンを独自のデータベースに保存し、モデル、Capability、プラグイン、サブエージェントは信頼できる Python ファクトリーで解決します。`HarnessBuilder().build(...)` が返す実行オブジェクトは、リビジョンが変わるまでキャッシュします。ツールカタログが大きい場合は、[ToolSearch](tool-search.md#host-integration) でソースをまとめます。

## 会話のターンをまたいでツール実行を保持する

ホストプロセスの存続中は一つの `ToolExecutionRuntime` を保持します。CodeAct の状態を使う場合は、スレッドごとに `CodeActStateOwner` も保持します。これにより、対応するシェルやランナーの呼び出しを、ターンをまたいでバックグラウンドで続けられます。

```python
from a13n_harness import (
    AgentSpec,
    CodeActStateOwner,
    HarnessBuilder,
    RunBindings,
    ToolExecutionConfig,
    ToolExecutionRuntime,
)
from a13n_harness.capabilities import ToolExecutionCapability


async def run_host(model) -> None:
    runtime = ToolExecutionRuntime()
    thread_values = CodeActStateOwner()
    try:
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=model,
            capabilities=(
                ToolExecutionCapability(
                    ToolExecutionConfig(mode="auto", foreground_wait_seconds=5.0)
                ),
            ),
        )
        result = await executable.run(
            "Start the task",
            bindings=RunBindings.embedded(tool_execution=runtime, codeact_state=thread_values),
        )
        print(result.output_or_raise())
    finally:
        await runtime.close(timeout_seconds=5.0)
        await runtime.join()
```

バインドされたエージェントには `tool_execution_info`、`tool_execution_result`、`tool_execution_wait`、`tool_execution_cancel` が提供されます。稼働中のストリームに指示を追加するには、`await stream.steer(msg)` でキューに入れるか、`immediate=True` で厳密な即時引き継ぎを求めるか、`immediate=True, best_effort=True` を指定します。

## 実行ごとの権限と送信前チェック

実行ごとに新しい `RunBindings` を組み立て、実行主体の識別情報、認証情報、`RequestContext(headers={...})`、`EnvironmentSource` のマウントを渡します。`HarnessState` が保持するのは、会話履歴とシリアライズ可能な Capability の状態だけです。

### モデル呼び出しを送信前に確認する

ホストが外部へのモデルリクエストごとに受け付けの判定やレート制限を行う場合は、送信前の `check(ModelCall)` を `RunBindings(model_call_check=...)` に渡します。課金との突き合わせには[利用量レコード](usage-and-limits.md#usage)を使います。

## イベントとストリーミング

`async with executable.stream(...) as stream:` の中ですべての `HarnessEvent` を読み取ります。実行リソースの後処理後に発行される最後の `HarnessRunResultEvent` を待ち、`result.status` を確認してから、採用した `HarnessState` と環境の状態、保留中のツール呼び出し、ワーカーのリースとフェンシングをアトミックにコミットします。詳しくは[ホストでチェックポイントを管理する](state-and-resume.md#host-checkpointing)を参照してください。
