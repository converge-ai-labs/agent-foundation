---
title: ファイルをアップロード・取得する
description: Service のスレッドに添付するファイルのアップロード、エージェントが公開したワークスペースのアセットのダウンロード、署名付きライフサイクル Webhook の購読方法を説明します。
---

会話にファイルを渡したり、エージェントが生成したファイルを取得したりするには、アセットを使います。ライフサイクル通知については、別ページの [Webhook ガイド](webhooks.md)を参照してください。

## アップロード

ローカルファイルを添付するには、まずファイルのバイト列をアップロードし、返されたアップロード ID を使ってアセットを作成します。`write` 権限を持つワークスペースの API キーが必要です。`A13N_SERVICE_URL` に Service のオリジン、`A13N_API_KEY` にそのキーを設定します。

1. `report.pdf` などのローカルファイルを選びます。ファイルサイズの上限はデフォルトで 8 MiB（`objects.upload_bytes`）です。
2. このアップロードに使う冪等性キーを決めます。同じリクエストを再試行する場合は、同じキーを使います。
3. `file` という名前のパートを含むマルチパートのフォームデータを送信します。

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: report-upload-1" \
  -F 'file=@report.pdf;type=application/pdf'
```

次の手順で使うため、レスポンスの `upload_id` を保存します。レスポンスには、ファイル名、コンテンツタイプ、サイズ、SHA-256 の `digest` も含まれます。アップロードされたバイト列はワークスペースに一時保存され、アセットや[スキルパッケージ](skills.md#add-a-skill)にできます。

新規アップロードでは `201` が返ります。呼び出し元、ワークスペース、キー、バイト列、ファイル名、コンテンツタイプがすべて同じであれば、再試行では同じアップロードが `200` で返ります。同じキーでファイルやメタデータを変更すると、理由が `idempotency_key_reused` の `409 conflict` が返ります。アップロードは、プリンシパルごとに `objects.upload_window_seconds` 秒あたり `objects.upload_limit` 件というリクエスト上限にもカウントされます。

## アセット

アップロード ID を使って、名前付きの変更できないアセットを作成します。上の手順で返された `upload_id` を `UPLOAD` に設定します。

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/assets" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"upload_id\": \"$UPLOAD\", \"name\": \"report.pdf\"}"
```

初回の作成では `201` とアセットの `id` が返ります。同じアップロードと名前で再度リクエストすると、既存のアセットが `200` で返ります。1 件のアップロードから作成できるアセットは最大 1 件です。再リクエストで名前を変更すると、競合エラーになります。

[メッセージのコンテンツ](agents-and-runs.md#submit-a-message)に、質問と一緒にアセット ID を追加します。

```json
[
  {"type": "text", "text": "Summarize the attached report."},
  {"type": "asset", "asset_id": "ast_..."}
]
```

エージェントを実行する権限を持つ ID でメッセージを送信します。実行時には送信者のアクセス権限で添付ファイルを読み取り、[添付ファイルの種類](agents-and-runs.md#attached-files)に応じて、メディア、テキスト、または実行環境内のファイルとしてエージェントに渡します。

アセットの取得と廃止には、次のリクエストを使います。

| 操作                                     | リクエスト                                                             |
| ---------------------------------------- | ---------------------------------------------------------------------- |
| アセットの一覧を取得                     | `GET /api/v1/assets`                                                   |
| メタデータとその ETag を取得             | `GET /api/v1/assets/{asset_id}`                                        |
| バイト列を添付ファイルとしてダウンロード | `GET /api/v1/assets/{asset_id}/content`                                |
| アセットを廃止                           | `POST /api/v1/assets/{asset_id}/retire` にアセットの `If-Match` を指定 |

廃止すると、廃止済みのアセットと新しい `ETag` が `200` で返ります。新しいメッセージには添付できなくなりますが、既存の履歴からは引き続き内容を読み取れます。

エージェントが生成したファイルを公開するには、`assets` ツールセットを有効にし、そのファイルが置かれた実行環境をエージェントに割り当てます。エージェントは `publish_asset` を呼び出します。返されたアセットの `source` には、生成元の実行、実行試行、ツール呼び出しが記録されます。公開できるファイルのサイズ上限は `objects.max_bytes` です。

Console の Chat では、エージェントが公開したファイルを会話内の添付ファイルからダウンロードできます。実行を開き直した後もダウンロードできます。廃止されたファイルにはその旨が表示され、ダウンロード操作は無効になります。

## Webhook

<span id="manage-in-console"></span> <span id="create-through-the-api"></span> <span id="payload-and-signature"></span> <span id="delivery-and-retries"></span>

個別の配信を確認するには、`GET /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}` を使います。打ち切りとなった配信が再試行の対象であれば、パスに `/redeliver` を付けて `POST` を送信します。`202` は再試行がキューに登録されたことを示します。設定方法と再試行の動作は、[ライフサイクル Webhook を受信する](webhooks.md#delivery-and-retries)を参照してください。
