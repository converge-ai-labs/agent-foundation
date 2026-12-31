---
title: HTTP API
description: WebUI の HTTP API と管理用 MCP エンドポイントにスクリプトやアプリを接続し、スレッドの作成、Run への追加指示、Inbox への投稿、更新のストリーミングを行います。
---

WebUI のリスナーは、自動化のために JSON HTTP API、WebSocket チャネル、管理用 MCP エンドポイントを提供します。インスタンスのキー（`Authorization: Bearer $HUI_API_KEY`）で認証します。完全なスキーマは `/api/openapi.json` または `/reference/harness-ui-openapi.json` を参照してください。

## MCP で Project・スレッド・Inbox を管理する

Streamable HTTP 対応の MCP クライアントを `$HUI_URL/api/automation/mcp` に接続し、`Authorization: Bearer <instance-key>` を指定します。

- **Project とスレッド：** Project の管理には `list_projects`、`get_project`、`create_project` を使います。会話の確認は `list_threads` と `get_thread(thread_id)`、新規作成は `create_thread(prompt, project_id?)` です。`send_thread_message(thread_id, message)` は、待機中なら Run を開始し、実行中なら追加指示を送ります。 `list_threads` は Project（`project_id` または `projectless`）、担当 Coordinator（`coordinator_thread_id`）、稼働状況（`active_only` の `true` は実行中、`false` は待機中）で絞り込めます。Coordinator の作成には Project ID と `coordinator: true` を指定します。Run を停止するには、`get_thread` で実行中の `receipt_id` を取得して `stop_thread(thread_id, expected_receipt_id)` を呼び、再度 `get_thread` で終了を確認します。
- **Inbox に投稿する：** `post_to_inbox(thread_id, kind, title, message)` を呼び出します。通常のスレッド、Coordinator、Bot のいずれかの既存の `thread_id` と、`kind`（`result`、`needs_human`、`milestone` のいずれか）、単独で読める Markdown の `message` を指定します。会話にターンを追加したり Run を開始したりせず、[Inbox](webui.md#read-your-inbox) の `item_id` を返します（`inbox.enabled` が必要です。[Inbox の HTTP ルート](#inbox)を参照）。

## スレッドを作成して入力を送る

以下を `conversation.sh` として保存します。`HUI_URL` と `HUI_API_KEY` が必要です。

```bash title="conversation.sh"
#!/usr/bin/env bash
set -euo pipefail
: "${HUI_URL:?Set the listener origin}"
: "${HUI_API_KEY:?Set the instance key}"

api() {
  local path=$1
  shift
  curl --silent --show-error --fail-with-body \
    -H "Authorization: Bearer $HUI_API_KEY" \
    "$HUI_URL$path" "$@"
}

api /api/setup | jq .
api /api/selectors | jq .
thread=$(api /api/threads -H 'Content-Type: application/json' \
  --data '{"title":"API conversation"}')
thread_id=$(jq -er '.thread_id' <<<"$thread")
printf 'Thread: %s\n' "$thread_id"

receipt=$(api "/api/threads/$thread_id/submit" \
  -H 'Content-Type: application/json' \
  --data '{"parts":["Reply with one short greeting. Do not use tools."]}')
receipt_id=$(jq -er '.receipt_id' <<<"$receipt")
printf 'Receipt: %s\n' "$receipt_id"

while true; do
  operation=$(api "/api/operations/$receipt_id")
  status=$(jq -er '.status' <<<"$operation")
  case "$status" in
    preparing|running) sleep 1 ;;
    completed|suspended|failed|cancelled) break ;;
    *) printf 'Unexpected status: %s\n' "$status" >&2; exit 1 ;;
  esac
done

jq '{status, outcome, failure}' <<<"$operation"
api "/api/threads/$thread_id/transcript" | jq .
if [[ "$status" == suspended ]]; then
  api "/api/threads/$thread_id/decisions" | jq .
fi
```

### 会話に Project を指定する

`GET /api/selectors` から `project_id` を選び、スレッドを作成する際に指定します。

```json
{"title":"Repository conversation","defaults":{"project_id":"project-main"}}
```

作業を送信する前に、`GET /api/threads/{thread_id}/configuration` で解決済みの作業ディレクトリを確認してください。

### 実行中の操作を変更する

- **追加指示：** `POST /api/operations/{receipt_id}/steer` に `{"parts":["Focus on the configuration files."]}` を送ります。
- **キャンセル：** `POST /api/operations/{receipt_id}/cancel` を呼び出します。
- **ツール実行：** 一覧は `GET /api/threads/{thread_id}/tool-executions`、キャンセルは `POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel` です。

### 外部のツール実行に応答する

オーナー向け API の `GET /api/threads/{thread_id}/tool-executions?kind=external&active=true` で、未処理の外部実行を一覧表示できます。各項目には `external.kind`、`external.awaiting_response`、`external.arguments` が含まれます。

`POST /api/threads/{thread_id}/tool-executions/{execution_id}/respond` に、質問への回答なら `{"status":"succeeded","value":{"answers":{"Which option?":"Option label"}}}`、失敗の報告なら `{"status":"failed","error":"Reason"}` を送ります。応答が受理されると実行中の Run に入力がキューイングされ、処理を止めている選択があればその解決を待ちます。スレッドが待機中なら新しい Run を開始します。正規化後に同一の応答を再送すると `200`、処理済みまたは自分で閉じた実行に異なる応答を送ると `409` が返ります。アーカイブ済みのスレッドは応答を受け付けません。

`POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel` は、Agent を再起動せずに未処理の外部実行をその場で閉じます。共有先のゲストは外部実行を確認・処理できません。

## Run 限定の実行環境

スレッドに保存された設定を変更せず、特定の `/submit` 呼び出しに限って実行環境、モデル、推論の設定を上書きできます。

```json
{
  "parts": ["Review this project"],
  "environment": {
    "environment_profile_id": "environment-sandbox",
    "local_roots": ["/absolute/path/to/code"],
    "environment_bindings": [],
    "default_environment": "code"
  }
}
```

`default_environment` にはディレクトリの別名を指定します。`/absolute/path/to/code` からは `code` が生成されます。保存済みの `workspace` と `workspace-N` は、引き続きローカルフォルダーを並び順で参照します。

`/submit` には `model_id`、`thinking`、`fast`、`reasoning_mode` も任意で指定できます。

### 入力要素の順序を指定する

ルートの `/submit` と `/steer` では、文字列とアップロード済みの添付 ID を希望の順序で `parts` に指定できます。

```json
{
  "parts": [
    "Compare ",
    {"attachment_id": "attachment-first"},
    " with ",
    {"attachment_id": "attachment-second"}
  ]
}
```

添付ファイルは事前に `POST /api/threads/{thread_id}/attachments` でアップロードしてください。

## 主なエンドポイント

### 選択・履歴・ライフサイクル

| ルート                                          | 用途                                                 |
| ----------------------------------------------- | ---------------------------------------------------- |
| `GET /api/threads/{id}/decisions`               | 保留中の質問、ツール実行の承認、外部ツールを一覧表示 |
| `POST /api/threads/{id}/decisions`              | 保留中の選択に回答                                   |
| `GET /api/threads/{id}/inputs` / `/transcript`  | ユーザーのターンや全メッセージ履歴をページ単位で取得 |
| `DELETE /api/threads/{id}?expected_version=<v>` | 待機中のルートスレッドを完全に削除                   |

### 再利用可能なリソースを編集する

`GET/PUT /api/configuration/sources/{path}` で YAML ファイル（例：`devices/build.yaml`、`web_providers/research.yaml`）を読み取り・更新し、`/api/auth/keys` でシークレットを管理します。

### スレッドに保存された選択を変更する

`PATCH /api/threads/{id}/configuration` で更新するか、Project のデフォルトをプレビュー・適用します。

### Bot

`/api/bot/*` で常時稼働の Bot の会話と状態を管理します。[Bot](bot.md) を参照してください。

### Inbox

`/api/inbox/*` から、Agent が投稿した項目を読んだり処理したりできます（[Inbox を読む](webui.md#read-your-inbox)を参照）。`GET /api/inbox` は、ページ分割に関係なく、すべての Open 項目の未読数 `unread_count` とグループ別の未読数 `unread_by_group` を返します。質問には `{"group":"needs_you"}`、結果とマイルストーンには `{"group":"updates"}` を指定します。`POST /api/inbox/mark-read` は選択したグループの未読マークを消し、`POST /api/inbox/mark-done` は加えて、そのグループの Open 項目をすべて Done にします。どちらもすべてのページを対象とし、他のグループを変更せず、`204 No Content` を返します。

### Coordinator・MCP・ホストツール

- **MCP と Connector：** `/api/mcp/*` と `/api/connectors/*` から、保持されている MCP クライアントの確認・切断、[MCP サーバーから求められた入力](mcp.md#human-input-from-mcp-servers)への応答、OAuth Connector の管理を行います。
- **ホストのファイル・Git・ターミナル：** コンピューターの共有が有効なら、ファイルの参照（`GET /api/host/files`）、Git の差分の確認（`GET /api/host/git/diff`）、ターミナルの起動（`POST /api/host/terminals`）ができます。

## メモリの確認

`/api/memory/*` でグローバルと Project のメモリファイル、および自動整理の実行を確認できます。
