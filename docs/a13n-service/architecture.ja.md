---
title: Service の内部構造：分散実行、リースによるフェンシング、永続化される確定記録
sidebarTitle: アーキテクチャ詳解
description: Service の内部構造を解説します。accept/claim/execute/seal の状態遷移、S3 チェックポイントのリースによるフェンシング、参照元に基づく Outbox 経由の GC、Redis による暫定 SSE 配信、差分による使用量集計を扱います。
---

`a13n-service` は、ステートレスな `control` レプリカと、リースに基づいて動作する `worker` レプリカを使って、マルチテナントのエージェント実行を水平スケールします。このページでは、テナントを厳密に分離し、クラッシュから復旧できるようにしながら、データベースのトランザクションを長時間保持せずに実行を進める仕組みを解説します。運用コマンドや API の使い方は、[Service を運用する](operations.md)および[エージェント・会話・実行](agents-and-runs.md)を参照してください。

## 実行の 4 段階の状態遷移（`accept` → `claim` → `execute` → `seal`）

Service は、HTTP リクエストハンドラーの外で、リースを取得した `worker` レプリカにエージェントのターンを実行させます。PostgreSQL のセッションとトランザクションは、4 段階の状態遷移に伴う短いアトミックな更新に限って使います。LLM の推論、ツールの結果待ち、オブジェクトのアップロード、SSE の配信は、トランザクションの外で行います。

```mermaid
sequenceDiagram
    participant Client as クライアント
    participant Control as control レプリカ
    participant PG as PostgreSQL（正本）
    participant Redis as Redis（ワーカー通知と SSE）
    participant Worker as worker レプリカ
    participant S3 as オブジェクトストレージ（zstd）

    Client->>Control: POST /api/v1/threads/{id}/inbox (Idempotency-Key)
    Control->>PG: 1. ACCEPT：inbox_entry を挿入し、実行のリビジョン・マウント・ポリシーを固定
    Control->>Redis: ワーカーに処理の到着を通知
    Control-->>Client: 201 {thread, entry, run}
    Worker->>PG: 2. CLAIM：試行のリースを取得（更新可能なハートビートとトークン）
    loop 3. EXECUTE（DB トランザクション外）
        Worker->>Redis: 暫定版の AG-UI ストリームフレームを配信
        Worker->>S3: 変更不可の zstd 圧縮済み状態・末尾データ・表示ページを書き込み
        Worker->>PG: 短いトランザクションでリースを検証し、実行のチェックポイント参照を更新して削除を Outbox に登録
    end
    Worker->>PG: 4. SEAL：実行の確定ステータス、出力、usage_at_seal、Webhook の Outbox を確定
```

1. **Accept：** 呼び出し元の RBAC（`run` 操作）と、`(workspace_id, principal_id, request_key)` による冪等性を検証します。`inbox_entries` に行（`message`、`child_result`、`child_message`、`tool_result`、`browser_handback`、`desktop_handback` のいずれか）を挿入します。スレッドが実行を開始できる場合は、新しい `runs` の行に `agent_revision_id`、`app_activation`、`execution` ポリシー、`RunConfiguration`、`RequestContext` を固定します。
2. **Claim：** `worker` レプリカは、更新可能なリース期限を持つ番号付きの `Attempt` 行を作成し、実行可能な Run を取得します。`ExecutableAgent` を組み立てる直前に、データベース接続を解放します。
3. **Execute：** ワーカーは Harness をメモリ上で動かし、暫定イベントを Redis に配信します。また、zstd で圧縮したチェックポイントオブジェクトを、試行ごとに異なるランダムキーで S3 にアップロードします。参照先の切り替えは、ワーカーが現在の試行のリースを保持していることを検証する、ミリ秒単位の PostgreSQL トランザクションでコミットします。
4. **Seal：** 確定結果（`completed`、`waiting`、`failed`、`cancelled`）を変更不可の記録として保存し、取り込み済みの受信箱エントリーを `consumed` にします（`incorporated_checkpoint_seq`）。また、`usage_at_seal` のスナップショットを取り、ライフサイクルの Webhook をトランザクション内で Outbox に登録します。

## `Run` と `Attempt` の違いと、リースを失ったワーカーのフェンシング

論理上の **Run** と、ワーカー上で実際に処理する **Attempt** を分けています。この分離により、クラッシュ時には別のワーカーが処理を引き継ぎ、複数のワーカーが処理の所有権を持つスプリットブレインによるデータ破損を防げます。

- **ワーカーのクラッシュやプリエンプション：** ワーカーが停止して試行のリースが切れると、定期スイープによって実行を再取得できる状態に戻します（`attempts < max_attempts`）。新しいワーカーは `Attempt N+1` を取得し、最後にコミットされた `runs.checkpoint` を S3 からダウンロードします。割り当てられた受信箱エントリーや `resume` の判断のうち、取り込みが `incorporated_checkpoint_seq` にまだ記録されていないものを再投入し、**同じ** `run_id` で、当初固定されたエージェントリビジョンを使って処理を続けます。
- **アップロード前のリース確認と参照更新のフェンシング：** 試行は、ローカルで把握しているリースの残り時間が `objects.timeout` 秒未満の場合、S3 へのチェックポイントのアップロードを開始しません。ネットワークの停滞で、すでに交代したワーカーによるアップロードが遅れて届いても、S3 の各キー（`orgs/{org}/runs/{run}/state/{attempt}/{128-bit-random}`）への書き込みは一度きりで、並行するワーカーはそれぞれ別のキーに書き込みます。`runs.current_attempt_id` は後継の試行に切り替わっているため、交代したワーカーが後から PostgreSQL で参照先を更新しようとしても、トランザクションは拒否されます。

## 参照元で管理するオブジェクトストレージと専用の削除プール

Service は無条件の S3 `PUT` を使い、更新可能なオブジェクトカタログを別テーブルとして持ちません。オブジェクトに到達できるのは、実行のコミット済み `checkpoint`、`tail`、表示 `pages` のカタログ、`compactions` 行のいずれかから参照されている場合に限ります。

| オブジェクトのプレフィックス                                | 内容                                                                                               | 回収のタイミング                                                                                          |
| ----------------------------------------------------------- | -------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `orgs/{org}/runs/{run}/state/{attempt}/{random}`            | 圧縮済みの `HarnessState`（`a13n.usage` は除去済み）                                               | 参照先を切り替える際に、差し替えられた状態と末尾データのキーを `checkpoint_cleanup` Outbox に登録します。 |
| `orgs/{org}/runs/{run}/tail/{attempt}/{random}` と `pages/` | 表示用の最新の末尾データと、ページ単位で確定済みの AG-UI トランスクリプト                          | 試行の引き継ぎ時と実行の最終確定時に、差し替え済み、または孤立した試行のキーを回収します。                |
| `orgs/{org}/runs/{run}/contents/` と `subagents/`           | 外部ストレージに移した大きなバイナリデータと、完了したインラインサブエージェントのチェックポイント | あとから分岐や再開ができるように、実行の確定時に固定した保持対象に含めます。                              |
| `compactions/{workspace}/{hash}/{kind}.json`                | 必要なデータを取り込み、単体で扱えるバックグラウンド圧縮の入力と要約結果                           | `disposition` が確定し、リースが期限切れになった後、`checkpoint_cleanup` 経由で削除します。               |

S3 を使うデプロイでは、`control` / `all` レプリカが削除専用の接続プール（`objects.cleanup_max_pool_connections`、既定値 `4`）を用意します。このプールはフォアグラウンドの読み取り用（`objects.max_pool_connections`、既定値 `32`）とは分離されているため、プレフィックスを走査するガベージコレクションがユーザー向け API の読み取り容量を消費しません。

## 二系統での観測、単調に取り込む使用量差分、全文検索

Service は、**データベース上の変更不可の確定記録**と、**そこから派生するリアルタイムの表示データ**を分けています。確定記録の不変性は、`audit_events`、`agent_revisions`、`skill_revisions`、`uploads`、`usage_records`、および確定済みの `runs` に対する PostgreSQL の `BEFORE UPDATE/DELETE` トリガーで保証されます。

- **Redis による暫定セッションストリームと正規の表示ページ：** `GET /api/v1/sessions/{id}/stream` は Redis Streams の末尾を追い、どの `control` レプリカからでもトークンを即時に配信します。再接続したクライアントや Console の Debug ビューは、PostgreSQL/S3 からコミット済みの表示ページと末尾データへの参照を読み取ります。このため、Redis が再起動しても、表示内容は確定した状態に収束します。
- **`model_dispatches` による予約と差分の `usage_records`：** 各 LLM 呼び出しの前に、ワーカーは短いトランザクションで、`max_usage.requests` の枠に対する予約を `model_dispatches(call_id, ...)` に記録します。使用量の差分は書き込み元が一つのスコープごとに単調に取り込まれ（`after_sequence <= stored_sequence`）、呼び出し時点で固定された `price_snapshot` が適用されます。期限切れの試行から遅れて届いた使用量も記録されますが、その試行によるチェックポイントの更新は許可されません。
- **PostgreSQL 拡張不要の Jieba と `tsvector` による実行検索：** `/sessions`、`/threads`、`/runs` の `text_query` フィルターは、GIN インデックスを持つ PostgreSQL 内部の `tsvector` 列（`runs.search_vector`）を使います。この列の値は、バージョンを固定した決定的な `jieba` トークナイザーを使い、データベースセッション外の Python 処理で生成します。識別子は camelCase/snake_case を分割し、メッセージは先頭と末尾からユーザー分を最大 8 KiB、アシスタント分を最大 16 KiB 抽出します。ベクトルの容量は、中間ターンを FIFO で削除して最大 512 KiB に抑えます。カスタムの PostgreSQL C 拡張は不要です。
