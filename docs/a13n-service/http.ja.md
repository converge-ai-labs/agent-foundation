---
title: HTTP の規約
description: Service HTTP API の認証ヘッダー、ワークスペースの選択、Idempotency-Key による再送、ETag による条件付き更新、カーソルによるページネーション、構造化エラー形式を説明します。
---

Service の JSON API ルートはすべて `/api/v1` 以下にあります（OpenAPI スキーマは `/api/v1/openapi.json`、対話型エクスプローラーは `/api/v1/docs`）。リクエストボディに未定義のフィールドがあると、リクエストは拒否されます。タイムスタンプの形式は RFC 3339 です。リソース ID には種類ごとのプレフィックス（`ws_`、`ap_`、`sk_`、`sess_`、`thread_`、`run_`）が付きます。モデルの識別には `key` を使います。

## 認証

`A13N_SERVICE_URL` にデプロイ環境のベース URL（例：`https://service.example.com`）を、`A13N_API_KEY` にワークスペースの [API キー](identity.md#api-keys)を設定します。キーを Bearer [REDACTED] として送信します。

```sh
curl -i "${A13N_SERVICE_URL%/}/api/v1/agents" -H "Authorization: Bearer $A13N_API_KEY"
```

ログイン Cookie（`/api/v1/auth/login`）を使うブラウザークライアントでは、`GET`、`HEAD`、`OPTIONS` 以外のリクエストに `X-CSRF-Token` を含め、`Origin` を `server.public_url` に一致させる必要があります。アカウント管理、キーの発行、招待にはログインセッションが必要です。

### ワークスペース

- **API キー：** キーに紐づいたワークスペースが自動で選択されます。追加のヘッダーは不要です。
- **ログインセッション：** ワークスペースを対象とするルート（`/agents`、`/threads`、`/runs` など）には、`X-Workspace-ID: ws_...` を送信します。

## 同時更新の制御

条件付きの書き込みでは、他のユーザーによる変更を上書きしないように `If-Match` を使います。

1. `GET` でリソースを取得し、レスポンスの `ETag` ヘッダーの値を引用符ごとコピーします。
2. `PATCH`、`PUT`、`DELETE` で `If-Match: "<id>:<version>"` を送信します。省略すると `428 precondition_required`、値が古い場合は `412 precondition_failed` が返ります。古い場合は、再試行する前にリソースを取得し直してください。

```sh
ETAG='"ap_example:1"'
curl -i -X PATCH "${A13N_SERVICE_URL%/}/api/v1/agents/ap_example" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $ETAG" \
  -d '{"description": "Answers billing questions"}'
```

スレッドの受信箱を編集する場合や、実行環境やメモリのマウントを変更する場合は、**スレッドの** ETag を使います。モデルの ETag には、ID の代わりにモデルのキーを使います。

メモリ、Memory Space、スタンドアロンメモリの整理ポリシーの各ビューは `Cache-Control: no-store` を返します。設定を変更する際は各ビューの `ETag` を使います。ファイルの使用量やスケジューラーの進捗はタグが変わらなくても更新されるため、必要なときに最新のビューを取得してください。

## 冪等なリクエスト

`/threads`、`/threads/{id}/inbox`、`/runs/{id}/fork`、`/runs/{id}/resume`、`/schedules`、`/schedules/{id}/dispatch`、`/finding-analyses`、`/uploads` に `POST` する場合は、一意の `Idempotency-Key`（可視 ASCII 文字で 1～512 文字）を送信します。レスポンスを受け取れなかったときに安全に再試行できるよう、キーとリクエストボディをそのまま保持してください。同じ内容を再送すると `200` が返ります。同じキーを異なるペイロードに使うと `409` の `idempotency_key_reused` が返ります。

## ページネーション、ストリーム、エラー

- **カーソルによるページネーション：** `limit`（`1`～`100`、既定値は `50`）を指定し、`next_cursor` が `null` になるまで、同じクエリフィルターで `next_cursor` をたどります。
- **SSE ストリーム：** `GET /api/v1/sessions/{session_id}/stream` を購読するか（[ストリームを利用する手順](stream-and-read-results.md#follow-a-session-stream)）、範囲を区切って取得します（[大きな API の結果を読み取る](reading-api.md)）。
- **エラー：** `error.code` に応じて処理を分岐します（`invalid_argument` 400、`unauthenticated` 401、`forbidden` 403、`not_found` 404、`already_exists` / `conflict` 409、`precondition_failed` 412、`payload_too_large` 413、`disabled` 422、`precondition_required` 428、`rate_limited` 429〔`Retry-After` 付き〕、`internal` 500、`unavailable` 503）。トラブルシューティング用に `X-Request-Id`（`error.request_id`）を保持してください。
