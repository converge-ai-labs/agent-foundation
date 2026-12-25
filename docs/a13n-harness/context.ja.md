---
title: コンテキストと作業状態
description: ランタイムやワークスペースの動的なコンテキストを追加し、作業メモやタスクリストを保持して、長くなった会話履歴を圧縮します。
---

コンテキスト用の Capability はモデルリクエストに情報を追加します。作業状態は構造化されたタスクとメモをターン間で引き継ぎます。会話が長くなった場合は、履歴を圧縮してモデルのコンテキストウィンドウに収めます。

## 用途に合った仕組みを選ぶ

| 要件                                             | 仕組み                                                                 |
| ------------------------------------------------ | ---------------------------------------------------------------------- |
| 現在時刻、利用量、実行のメタデータ               | `RuntimeContextCapability`                                             |
| ワークスペースの構成やプロジェクトの `AGENTS.md` | `WorkspaceOutlineCapability` と `FileContextCapability`                |
| ターンをまたぐタスクやメモ                       | [作業状態](#working-state)（`WorkingStateCapability`）                 |
| 長く続くスレッドの履歴を短縮                     | `CompactionCapability`、`HandoffCapability`、`executable.compact(...)` |
| プロバイダーのコンテキスト上限超過から復旧       | コンテキスト復旧（既定で有効）                                         |
| スレッドをまたいで知識を永続化して共有           | [ファイルメモリまたはレコードメモリ](memory.md)                        |

## 組み込みと独自のコンテキストを追加する

`HarnessBuilder` にワークスペース用の組み込み Capability を追加するか、`AbstractModelContextCapability` を実装します。静的なブロックは、`request.history.matches_latest(block)` を使って変更があるときだけ追加します。

```python
from a13n_harness.capabilities import (
    FileContextCapability,
    RuntimeContextCapability,
    WorkspaceOutlineCapability,
)
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextPlacement,
    ModelContextProjection,
)


class WorkspaceGuide(AbstractModelContextCapability):
    async def wrap_model_context(self, ctx, request, handler):
        projection = await handler(request)
        block = ModelContextBlock(
            source_id="example.guide",
            key="workspace",
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content="Workspace guidance: run focused tests before committing.",
        )
        if request.history.matches_latest(block):
            return projection
        return ModelContextProjection(blocks=(*projection.blocks, block))
```

`FileContextCapability` は論理的な実行ごとに一度、ワークスペースのルートにある `AGENTS.md` を読み込みます。また、直下のディレクトリにある `AGENTS.md` と `.agents/skills` のエントリーポイントの手がかりを検出します。

## 作業状態

`WorkingStateCapability` は構造化したメモとタスクのチェックリストを `HarnessState` に保存します。生のメッセージ履歴を増やさず、ターン、チェックポイント、履歴の圧縮をまたいで情報を保持できます。独立したスレッド間で情報を共有する場合は[メモリ](memory.md)を使います。

## 実行の設定とホストの許可ルール

`RunBindings` に `RunConfiguration` を渡すと、拡張設定と HTTP(S) ホストの許可リストを各ツールやプラグインで共有できます。

SDK の Run は既定で `private_network_access="deny"` を使用し、公開アドレスへの直接接続だけを許可します。ローカルの Ollama、開発サーバー、MCP エンドポイントを使う場合は `RunBindings(configuration=RunConfiguration(private_network_access="allow_local"))` を渡します。`allowed_hosts` は独立して適用され、直接接続では既知のクラウドメタデータアドレスへのアクセスが引き続き遮断されます。

### ホストの許可ルールと正規表現

`allowed_hosts=None` はすべてのホストを許可し、空の集合はすべてを拒否します。各項目は、正規化されたホスト名全体に完全一致で適用されます。ホスト名をそのまま指定するか、`regex:` パターンを指定します（`re.fullmatch`）。

```python
from a13n_harness import RunBindings, RunConfiguration

configuration = RunConfiguration(
    allowed_hosts={
        "api.vendor.example",
        r"regex:(api|docs)\.example\.com",
        r"regex:(?:[a-z0-9-]+\.)*assets\.example\.com",
    },
    extensions={"example.reader": {"images": True}},
)
bindings = RunBindings.embedded(configuration=configuration)
```

## フィルター

リクエストフィルターは、保存済みの履歴を変更せず、送信前のモデルリクエストを加工します。

- **コールドスタートフィルター:** アイドル期間の後で、すでにモデルが読んだ古いツール結果に含まれる長すぎる文字列を短縮します。読み取った `SKILL.md` は対象外です。
- **画像準備フィルター:** `model_characteristics.image_input` で設定した画像数、保持率、base64 バイト数の上限、GIF ポリシーを適用します。

## 長いスレッドを圧縮する

実行中の自動圧縮、エージェントが明示的に開始する引き継ぎ、実行間にホストが開始する圧縮から選べます。

```python
from a13n_harness.capabilities import (
    CompactionCapability,
    CompactionPolicy,
    HandoffCapability,
)

# 1. Automatic compaction during a Run (defaults to 90% of context_window_tokens):
compaction = CompactionCapability(CompactionPolicy(trigger_tokens=100_000))

# 2. Agent-called summarize tool:
handoff = HandoffCapability()

# 3. Host-triggered out-of-band compaction on a settled checkpoint between Runs:
# compacted = await executable.compact(previous_state=saved_state)
```

新しいタスクを始める前に要約を促すには、`RunBindings.embedded(task_summary_reminder="initial_input")` を渡します。`HandoffConfiguration.new_task_summary_reminder_threshold` の既定値はモデルのコンテキストウィンドウの `0.50` です。そのエージェントで最初の通知を無効にするには `None` を指定します。ツール結果の後の通知は `summary_reminder_tokens` で個別に調整でき、`include_summary_reminder=False` で両方の通知を無効にできます。

履歴を要約した後も、Harness は現在の作業メモとタスクを圧縮済みの `HarnessState` に保持し、`CompactionSummaryEvent` を発行します。別経路でバックグラウンド圧縮を行うホストは、`run()` や `stream()` に `previous_state` と一緒に `compaction_result` を渡せます。
