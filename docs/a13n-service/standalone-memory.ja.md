---
title: スタンドアロンメモリのリファレンス
description: 履歴を持つスタンドアロンのファイルメモリや、Mem0 を使ったセマンティックレコードメモリを作成し、Service のスレッドに直接マウントしてリビジョンを管理します。
---

共有の [Memory Space](memory.md) を使わない場合は、スタンドアロンの**ファイルメモリ**（PostgreSQL に保存する変更履歴付きの Markdown ツリー）や**レコードメモリ**（Mem0 のセマンティックベクトルストア）をスレッドに直接マウントできます。

## ファイルメモリを作成する

PostgreSQL を使うファイルストアを作成します。`write` 権限が必要です。`guidance.system_preset` には `"general"` または `"journal"` を指定できます。

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "Team conventions", "type": "postgres",
       "guidance": {"system_preset": "general", "custom": "Record decisions with their reason.", "timezone": "UTC"},
       "always_load": ["README.md"]}'
```

メタデータや `always_load` を更新するには、`If-Match` を付けて `PATCH /api/v1/memories/{id}` を呼び出します。メモリを削除するには `DELETE /api/v1/memories/{id}` を使います。

### ファイルと変更履歴

変更履歴付きのファイルを参照、編集、復元できます。上限はファイルあたり 64 KiB、メモリあたり 32 MiB です。

| エンドポイント                                        | 操作                                                                        |
| ----------------------------------------------------- | --------------------------------------------------------------------------- |
| `GET /api/v1/memories/{id}/files?prefix=` / `/{path}` | ディレクトリ内のパスを列挙するか、ファイルの内容と ETag を取得します。      |
| `POST /api/v1/memories/{id}/files`                    | `{path, content}` を指定して作成します。                                    |
| `PUT` / `DELETE /api/v1/memories/{id}/files/{path}`   | ファイルの `If-Match` を使って更新または削除します。                        |
| `POST /api/v1/memories/{id}/files/move`               | 移動元の `If-Match` と `{source, destination}` を指定して名前を変更します。 |
| `GET /api/v1/memories/{id}/revisions` / `/{seq}`      | 変更履歴と差分の各変更箇所を確認します。                                    |
| `POST /api/v1/memories/{id}/revisions/{seq}/restore`  | 過去のリビジョンを新しいコミットとして復元します。                          |

## レコードメモリ

1. **メモリプロバイダーを作成します。** `POST /api/v1/memory-providers` で `mem0_platform`（`https://api.mem0.ai`）か、セルフホストの `mem0_oss`（`config.base_url`）を登録し、`POST /api/v1/memory-providers/{provider_id}/test` で接続を確認します。
2. **レコードメモリを作成します。**

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "User facts", "type": "mem0_platform", "provider_id": "memprov_...",
       "guide": "Record one stable fact about the user per record."}'
```

### レコードの参照と編集

実行開始時に `recall`（デフォルトは `true`）が有効なら、検索結果の上位レコードをコンテキストに追加します。件数は `memory.recall_limit` で指定し、デフォルトは 5 件です。レコードは `/api/v1/memories/{id}/records` で直接管理できます。`GET` でページ単位に取得し、`POST .../search`（`{query}`）で検索します。作成は `POST`（`{text}`）、更新は `PUT .../{record_id}`（`{text}`）、削除は `DELETE .../{record_id}` を使います。

## スレッドにメモリをマウントする

**スレッドの** `If-Match` を使って、1 スレッドにつき最大 8 個のスタンドアロンメモリをマウントできます。エージェント共通のデフォルトは `agent.config.memory_mounts` で設定できます。

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d '{"name": "team", "memory_id": "mem_...", "access": "write"}'
```

`memory` [ツールセット](tools.md#built-in-toolsets)を有効にすると、ファイルメモリのマウントでは `memory_file_*`（[ファイル用ツール](../a13n-harness/memory.md#what-the-model-gets)）、レコードメモリのマウントでは `memory_record_*` を使えます。アクセスが `read` のマウントでは、読み取りと検索のツールだけを利用できます。
