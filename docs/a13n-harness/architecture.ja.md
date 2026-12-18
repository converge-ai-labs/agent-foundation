---
title: Harness の内部構造：実行エンジン、状態、復旧
sidebarTitle: アーキテクチャ詳解
description: ストリーム開始時の遅延準備、ModelAttempt のループ、即時ステアリング時の引き継ぎ、プロンプトキャッシュのプレフィックス維持、HarnessState のシリアライズを解説します。
---

`ExecutableAgent` の構築と、`run()`、`stream()`、`live()`、`compact()` の実行時に、`a13n-harness` の内部で何が起きるかを解説します。API の使い方は、まず[エージェントと実行](agents-and-runs.md)と[状態と再開](state-and-resume.md)を参照してください。

## ビルド時のコンパイルと実行前の9ステップ

`HarnessBuilder.build()` は、不変の `AgentDefinition` を一度だけコンパイルします。有効なプラグインのファクトリーを解決し、独自の宣言型 `Capability` の型を検証し、独自に定義したコスト計算用の Capability が上書きしない限り `PricingCatalog` を固定します。Pydantic AI の `Agent.from_spec()` も一度だけ呼び出すので、並行する実行（Run）は再構築せずに静的スキーマを共有できます。

`executable.stream(...)`（または `run(...)`）に入ると、モデルやツールのネットワーク I/O より**前に**、決まった順序で次の9ステップを実行します。

1. **環境の入力を検証する：** 接続を開かずに、`environment`、`environments`、`default_environment`（または `RunBindings.environment`）を正規化します。
2. **ID を割り当てる：** 外部に公開する Harness の `run_id` を生成します。`previous_state.thread_id` は引き継ぎ、なければ新しい `thread-...` ID を発行します。
3. **未接続のマウントを登録する：** `EnvironmentSource` オブジェクトに不透明なマウント ID を割り当て、実行とスレッドの来歴を示すメタデータを付与します。
4. **マウントの初期スナップショットを公開する：** マウントのルートをアトミックに公開します。背後のサンドボックスは、ツールまたは `input_factory` が初めてアクセスするまで開きません（**遅延アクティベーション**）。
5. **`input_factory` を呼び出す：** 指定されている場合、`RunInputFactory(RunPreparationContext)` を最大1回実行します。
6. **セマンティック入力を正規化する：** テキストとメディアを順序どおりに展開し、保留中の `compaction_result` や `DeferredToolResume` があれば適用します。
7. **`AgentContext` を構築する：** `thread_id`、`AgentContextState`、バインド済みの `Environment` ファサード、`RunConfiguration`、`RequestContext`、構築済みの `SubagentCollection` を確定します。
8. **実行単位でプラグインをバインドする：** `BoundPluginContext` を確定し、論理的な実行ごとに `ContextualMCP` の置き換え先を一度だけ解決します。内部で再試行する場合も、解決済みの MCP インスタンスを再利用します。
9. **ミドルウェアチェーンを組み立てる：** 外側の `AbstractHarnessPlugin.wrap_run()` フックを準備します。実際の処理は遅延され、呼び出し元がストリームを初めて反復したときに始まります。

## 論理的な実行と内部の `ModelAttempt` ループ

1回の論理的な Harness 実行は、公開用の `run_id`、`AgentContext`、環境スコープ、プラグイン呼び出し、`RunUsage` の使用量台帳をそれぞれ1つ持ちます。内部では、ストリームの一時的な切断、コンテキスト上限超過時の圧縮、即時ステアリングに対応するために、**複数の `ModelAttempt` を順次実行**することがあります。

```mermaid
sequenceDiagram
    participant Caller as 呼び出し元
    participant Harness as Harness コーディネーター
    participant Plugins as プラグインミドルウェア
    participant PAI as Pydantic AI の試行
    participant Model as LLM プロバイダー

    Caller->>Harness: async with executable.stream(...)
    Harness->>Harness: 9ステップの準備（モデル I/O はまだ行わない）
    Caller->>Harness: __anext__()
    Harness->>Plugins: wrap_run(exchange, call_next)
    loop 上限まで ModelAttempt を順次実行
        Harness->>PAI: run_stream_events(attempt_id, conversation_id=thread_id)
        PAI->>Model: ストリーミングリクエストとツール呼び出しループ
        alt 検証済みの出力またはネイティブの遅延実行バッチ
            PAI-->>Harness: 終了状態の候補
        else ストリーム途中の一時的な中断または即時ステアリング
            PAI-->>Harness: 部分メッセージと完了済みツールの戻り値
            Harness->>Harness: 履歴を確定し、エラー時はバックオフ。AgentContext と MCP は引き継ぐ
        end
    end
    Harness->>Plugins: 終了状態の候補を返し、ミドルウェアを抜ける
    Harness->>Harness: 最終 HarnessState をエクスポートし、開いた環境マウントを閉じる
    Harness-->>Caller: HarnessRunResultEvent（後処理の完了後に発行）
```

各 `ModelAttempt` は、一意の試行 ID を上流の Pydantic AI に渡します。一方、テレメトリーの関連付けとゲートウェイでのプロンプトキャッシュの再利用のために、`conversation_id=thread_id` は固定します。Service などのホストは、論理的な Harness 実行1回を、永続実行を担うワーカー側の**1回**の試行に対応付けます。内部の `ModelAttempt` の再試行も、ホスト側では同じ試行の中で行われ、すでに完了したツールの結果を再利用します。

## 即時ステアリングとホストが保持するツール実行

`steer(..., immediate=False)` は、ユーザーの指示を次のモデルターンの境界までキューに入れます。厳密な即時ステアリング（`immediate=True`）には `RunBindings.tool_execution`（`ToolExecutionRuntime`）が必要です。受け入れ準備に使える5秒の間に、進行中の処理のフェーズに応じてアトミックに処理を切り替えます。

| `steer(immediate=True)` 時のフェーズ | 内部での引き継ぎ                                                                                                                                                                                                                              |
| ------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **メインモデルの生成中**             | 進行中の `ModelAttempt` をキャンセルし、残りの出力を回収します。使える部分出力を assistant ロールの履歴に確定し、新しい指示を渡して次の `ModelAttempt` を始めます。                                                                           |
| **ツールのレビュー、検証、実行中**   | ネイティブの試行を継続したまま、対応する呼び出し（`exec-*` のシェル実行とトップレベルの CodeAct）のフォアグラウンド待ちを解除します。保持される実行受付情報を記録することで、バックグラウンドプロセスを止めずに指示をモデルへすぐに届けます。 |

即時ステアリングは `ModelRecoveryPolicy` の失敗許容回数を消費しません。まだ反映されていないステアリングのメッセージは `export_state()` 時に Capability の `steering` 名前空間に保存されるため、正常に終了して再起動したあとも指示を引き継げます。

## プロンプトキャッシュのプレフィックス維持とコンテキスト投影

現在の LLM プロバイダーは、同じ会話のターン間で共通するプレフィックスの KV キャッシュを再利用します。過去のメッセージを変更したり、毎回変わるタイムスタンプをシステムプロンプトの先頭に差し込んだりすると、キャッシュのヒット率が下がります。Harness は次の3つの仕組みでプレフィックスを安定させます。

1. **追記型の `ModelContextBlock` 投影：** `AbstractModelContextCapability` を実装した Capability は、`REQUEST_EPILOGUE` など、キー付きのブロックを出力します。`request.history.matches_latest(block)` を使うと、変更のないワークスペース概要やガイドを再出力せずに済みます。
2. **履歴を変更しない送信リクエストフィルター：** **コールドスタートフィルター**は、アイドル時間を挟んだあとで古く巨大なツール出力を切り詰めます。ただし、すでに読み込んだ `SKILL.md` は対象外です。**画像準備フィルター**は、`image_input` のバイト数と画像数の上限を適用します。どちらも送信リクエストのビューだけを加工し、元の `message_history` は変更しません。
3. **ディスクへの退避とオブジェクト参照による転送：** `ToolOutputPolicy(overflow="spill")` は、上限を超えた出力を書き込み可能なマウントの `.a13n/tmp/tool-results/` に保存し、サイズを制限したプレビューを履歴に残します。同様に `object_ref_tools` は、コンパクトな `ObjectStore` への参照をメッセージ履歴と承認カードに保持し、権限チェックに通ったあとでツール実行の境界内に限って base64 のバイト列を展開します。

## 再デコード不要の `HarnessState` とクラッシュ後の整合処理

`HarnessState`（`schema_version="1"`）は、認証情報を含まない、不変の Pydantic エンベロープです。次の5フィールドを保持します。

| フィールド            | 内容と内部の最適化                                                                                                                                                                                               |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread_id`           | 不変の会話 ID（`thread-<32-hex>` またはホストの `<prefix>_<id>`）。新しいスレッド ID を発行するのは `state.fork()` だけで、その際に `environment_states` もクリアします。                                        |
| `message_history`     | 元のオブジェクトから切り離された `ModelMessage` のタプル。`state.to_json_bytes()` は検証済みの UTF-8 履歴バイト列をそのまま再利用し、デコードもエンコードもやり直しません。                                      |
| `agent_context_state` | `capability_id` をキーとするバージョン付きの JSON マップ（`a13n.usage`、作業状態、CodeAct の `store`、インラインのサブエージェントなど）。認識できないプラグインキーはアップグレード時にもそのまま保持されます。 |
| `environment_states`  | マウント名をキーとする、認証情報を含まない `EnvironmentState` のマップ。マウントを閉じる前に、操作を制御するフェンスの内側で取得します。                                                                         |
| `refs`                | ホストが任意で提供する `StateStore` を指す `StoredRef` のタプル。インラインにあるサブエージェントの大きなチェックポイントやバイナリデータを外部に退避するために使います。                                        |

バッチの途中で中断したチェックポイントから再開するとき（`tool_recovery="declared"`）、Harness は `message_history` に残る未応答の `ToolCallPart` を調べます。

- `recovery_retryable()` で明示的にマークした呼び出しは、新たに渡された `RunBindings` の権限と承認ルールのもとで自動的に再実行されます。単一の実行に対する承認は、承認を得た実行にだけ適用されます。
- 副作用のある呼び出しや不明なツールの呼び出しについては、中断を明示した `ToolReturnPart` レコードを生成します。前のプロセスが呼び出しの途中で終了したことと、再試行前に外部の状態を確認する必要があることをモデルに伝えます。
