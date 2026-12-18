---
title: エージェント、スレッド、実行
description: Service の実行 API を使って、エージェントのリビジョンを固定し、冪等に受信箱へメッセージを送信します。待機中の実行への承認をまとめて送信する方法や、進行中の実行に指示を追加する方法も紹介します。
---

実行用のエンドポイントはすべて `/api/v1` 配下にあり、[ワークスペースの API キー](http.md#authentication)を使います。参照には `read`、実行・指示の追加・停止には `run`、エージェントの編集には `write` が必要です。そのまま使えるシェルスクリプトは、[アプリケーションを連携する](connect-application.md#direct-http-integration)を参照してください。

- **エージェントのリビジョン:** バージョン管理された変更不可の設定です（`ap_...` とリビジョンの組み合わせ）。
- **セッションとスレッド:** スレッドには 1 つの会話履歴が入ります。セッションは、フォークや非同期の子スレッドなど、関連するスレッドをまとめます。
- **実行（Run）:** スレッドの受信箱を処理して会話を進める、受理済みの 1 回の処理です。

## エージェント

エージェントは Console の **エージェント → 手動で作成** から作成できます。API から作成するには、`GET /api/v1/models` で取得した登録済みのモデルキーを指定して、`POST /api/v1/agents` を呼び出します。

```json
{
  "name": "Support",
  "config": {
    "model": "your-model-key",
    "instructions": "Answer product questions precisely."
  }
}
```

編集すると、番号付きの新しいリビジョンが公開されます。編集には `POST /api/v1/agents/{agent_id}/revisions` に `{config, note?, make_default?}` と `If-Match` を渡します。リビジョンを固定していない実行は、開始時点の既定のリビジョンを使います。進行中の実行は、取得済みのリビジョンを使い続けます。下書きの検証には `POST /api/v1/agents/validate` を使います。

<span id="set-approvals-and-automatic-review"></span> <span id="configuration-fields"></span> <span id="context-compaction"></span> <span id="tool-permissions"></span> <span id="client-tools-and-questions"></span> <span id="subagents"></span>

- [エージェントを設定する](agent-configuration.md)

## 会話を始める

一意の `Idempotency-Key` ヘッダーを付けて `POST /api/v1/threads` を呼び出します。最初の受信箱エントリーとともにスレッドが作成され、`session_id` を省略した場合はセッションも作成されます。受付結果の `{thread.id, thread.session_id, entry.id}` を保存し、`entry.assigned_run_id` から実行を追跡します（[結果の取得とストリーミング](stream-and-read-results.md#results)）。

過去の会話を検索するには、`/sessions`、`/threads`、`/runs` に `?text_query=...` を指定します。

## アプリからリアルタイムの会話を始める

`control` または `all` レプリカで [Realtime API（Alpha）](realtime.md)を使います。リアルタイム対応のプライマリモデルを選び、アプリのバックエンドから使い捨てチケットを取得してクライアントに渡します。`ready` の後、クライアントは選択したモデルが対応するトランスポートと入力形式でテキスト、音声、画像を送信できます。同じスレッドに進行中の処理がなければ、新しい呼び出しで保存済みの履歴を引き継げます。

## メッセージを送信する

追加のメッセージは、`agent_id`、`input`、必要に応じて `delivery` を指定し、新しい `Idempotency-Key` を付けて `POST /api/v1/threads/{thread_id}/inbox` に送信します。

- **`delivery: "steer"`（既定）:** 互換性のある進行中の実行にメッセージを追加します。エージェント、リビジョン、オプションのいずれかに互換性がない場合は、HTTP 409 と `reason: "steer_incompatible"` が返ります。別の実行を開始するには `next_run` を使います。スレッドに進行中の処理がなければ、この方式でも実行を開始できます。
- **`delivery: "next_run"`:** 現在の実行が終わるまで受信箱で待機し、その後、別の実行を開始します。

保留中のエントリーに `blocked_by_run_id` がある場合は、応答待ちの実行またはスレッドを一時停止させた実行の ID が示されます。キューにある `pending` のエントリーを管理するには、スレッドの `If-Match` を使い、`PATCH` / `DELETE /api/v1/threads/{thread_id}/inbox/{entry_id}` または `PUT .../inbox/order` を呼び出します。今回の実行だけに適用する上書き設定やリクエスト数の上限は `options` で指定します。

```json
{
  "options": {
    "max_usage": { "requests": 40 },
    "overrides": { "instructions": "Answer in German." }
  }
}
```

<span id="caller-headers"></span> <span id="command-environment-variables"></span> <span id="retained-tool-executions"></span>

履歴のインポート、呼び出し元ヘッダー、実行ポリシーについては、[高度な実行オプション](execution-options.md)を参照してください。

### 添付ファイル

コンテンツのパートを 1～32 個指定します。`text`、アップロード済みの[ワークスペースの `asset`](files-and-webhooks.md#assets)、HTTP(S) URL、JSON を使用できます。

```json
{"content": [{"type": "text", "text": "Summarize this report."}, {"type": "asset", "asset_id": "ast_..."}]}
```

Service は、モデルが対応すると宣言しているメディアをネイティブ形式で送信し、64 KiB 以下のテキストはインラインで渡します。また、`workspace` 環境がマウントされている場合は `/workspace/.a13n/attachments/` にファイルを書き出せます。

## 待機、承認、質問

実行が人による承認（`pending.approvals`）や、クライアントツールまたは `ask_user_question` からの応答（`pending.calls`）を必要とする場合、その実行は `waiting` の状態で確定します。

```mermaid
sequenceDiagram
    participant App as Your application
    participant Service
    App->>Service: POST /threads or /inbox
    Service-->>App: Run 1 status = waiting (pending.approvals & pending.calls)
    App->>Service: POST /runs/{run_1}/resume (complete batch)
    Service-->>App: Successor Run 2 output
```

### 待機中の実行を再開する

保留中の ID をすべて網羅するように、`approvals` と `calls` の**両方**を `POST /api/v1/runs/{run_id}/resume` に送信します。新しい `Idempotency-Key` を付け、必要に応じて補足の `input` も指定します。Service は後続の実行を新しく作成し、元の実行は `waiting` のまま確定済みとして保持します。

```json
{
  "approvals": {"call_delete": {"action": "deny", "reason": "Keep the file"}},
  "calls": {
    "call_question": {
      "status": "returned",
      "value": {"answers": {"Which color?": "blue"}}
    }
  }
}
```

承認の判断には `{"action": "approve"}` または `{"action": "deny", "reason": "..."}` を使います。呼び出しの結果には `{"status": "returned", "value": ...}` または `{"status": "failed", "message": "..."}` を使います。

<span id="interrupt-fork-and-archive"></span>

## キャンセル、フォーク、アーカイブ

| 操作                                     | エンドポイント                                                   |
| ---------------------------------------- | ---------------------------------------------------------------- |
| 進行中またはキューにある実行を停止する   | `POST /api/v1/runs/{run_id}/cancel`                              |
| 終了した実行から新しいスレッドに分岐する | `POST /api/v1/runs/{run_id}/fork`（`fresh_environments` は任意） |
| スレッドを完全に閉じる                   | `POST /api/v1/threads/{thread_id}/archive`（`If-Match` が必要）  |

<span id="follow-a-session-stream"></span> <span id="traces"></span> <span id="find-and-improve-execution-issues"></span> <span id="configure-plugins-in-console"></span>

- [結果をストリーミングまたは取得する](stream-and-read-results.md)
- [実行を調べてエージェントを改善する](inspect-runs.md)
