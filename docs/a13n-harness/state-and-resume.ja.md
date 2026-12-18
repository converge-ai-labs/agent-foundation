---
title: 状態と再開
description: 会話のチェックポイントを保存し、HarnessState を JSON にシリアライズしてスレッドを分岐する方法と、人による承認で一時停止したエージェントの実行を再開する方法です。
---

`HarnessState` は持ち運び可能な Pydantic のチェックポイントです。スレッドの `thread_id`、メッセージ履歴、Capability ごとの状態（作業メモ、CodeAct の `store` の値、子の系譜など）を保持します。認証情報、稼働中のソケット、ホストのポリシーは `RunBindings` にのみ保持します。

## スレッドを継続、シリアライズ、分岐する

```python title="continue_thread.py"
import os
from a13n_harness import AgentSpec, HarnessBuilder, HarnessState

executable = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=str,
)

# Turn 1 -> serialize to JSON for PostgreSQL / SQLite / disk
first = await executable.run("Remember code 8492.")
saved_json = first.state.model_dump_json()

# Turn 2 -> restore and continue the same thread_id in a new run_id
restored = HarnessState.model_validate_json(saved_json)
second = await executable.run("What code did I give you?", previous_state=restored)

# Or fork into an independent branch with a fresh thread_id
branch = restored.fork()
forked_result = await executable.run("Try an alternate approach.", previous_state=branch)
```

ストリーミング中（`async with executable.stream(...) as stream:`）は、`await stream.export_state()` で安全な中間チェックポイントを取得できます。実行の後処理を終えた状態は、最後の `HarnessRunResultEvent.result.state` から読み取れます。

## 構造化された一時停止

ツールが承認（`ask`）、外部からの入力、または人の入力（`ask_user_question` やクライアントツール）を要求すると、実行は正常に閉じ、`result.status == "suspended"`、`result.state`、`result.deferred`（`deferred.approvals` と `deferred.calls`）を返します。

### 保留中の入力を使った再開が中断された場合の復旧

`result.state` と `result.deferred` は一緒に永続化します。回答や承認がそろったら、`DeferredToolResume` を使って新しい実行で再開します。ストリーミングによる再開が最初のモデルステップのコミット前に中断された場合は、エクスポートしたチェックポイントと `stream.pending_deferred_input` を組み合わせます。

```python
from a13n_harness import DeferredToolResume

answers = first.deferred.build_results(
    approvals={approval_call_id: True},
    calls={question_call_id: {"answers": {"Which scope?": "Focused"}}},
)
resumed = await executable.run(
    previous_state=first.state,
    deferred_resume=DeferredToolResume(first.deferred, answers),
)
```

## 応答のないツール呼び出しを再開する

ツールの一括呼び出し中にプロセスがクラッシュし、中断時のチェックポイントから再開する場合、Harness は明示的な `recovery_retryable()` の宣言と再開ポリシーに従って、応答のない呼び出しを処理します。安全と宣言された呼び出しだけを新しい権限で再実行します。冪等でない呼び出しは中断済みとし、モデルが先に外部状態を確認できるようにします。

## ホストでチェックポイントを管理する

複数のワーカーが稼働する本番ホストでは、次の手順に従います。

1. チェックポイントへの書き込みをスレッドごとのリースとフェンシングで保護し、古いワーカーが新しい進捗を上書きできないようにします。
2. クライアントに完了を通知する前に、`result.state` を環境の状態、`MemoryCursors`、保留中の `deferred` エンベロープと一緒にアトミックにコミットします。
3. 失敗時（`result.status == "failed"`）は `result.failure` を調べ、`result.state` を保持するか、前のターンのチェックポイントに戻すかを決めます。
