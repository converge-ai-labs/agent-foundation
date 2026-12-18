---
title: ライフサイクル Webhook を受信する
description: Service でワークスペースの Webhook エンドポイントを設定し、ペイロードの HMAC-SHA256 署名を検証して、実行やスケジュールのライフサイクルイベントを冪等に処理します。
---

ストリームを開いたままにせず、サーバーでライフサイクル通知を受け取るには Webhook を使います。Service から到達でき、署名を検証してイベントの重複排除に必要な記録を永続化できる受信側を用意します。準備ができたら、ワークスペースの管理者が購読を作成し、通知が 1 件届くことを確認します。

## Webhook

購読を設定すると、ワークスペースで発生したライフサイクルイベントのうち、指定したものが受信アプリケーションの HTTPS エンドポイントに送信されます。購読の管理と配信の確認には、ワークスペースの `admin` 権限が必要です。エンドポイントは、保存時と配信のたびに、デプロイ先の[アウトバウンドポリシー](configuration.md#outbound-requests)のチェックを通過する必要があります。

最初の動作確認では、購読を作成し、受信側で通知を検証して、対応する配信済みレコードを Console で確認します。イベントを発生させる前に、下記の手順に従って、受信側でリクエストの生のバイト列を検証できるようにしてください。

### Console で管理する

1. ワークスペースの **Settings → Webhooks** を開き、**Add Webhook** を選択します。
2. 名前と受信側のエンドポイント URL を入力します。`run.waiting`、`run.completed`、`run.failed`、`run.cancelled` を受信するには、**Common outcomes** を選択します。
3. 必要に応じて、エージェント、セッション、スレッドを指定してイベントを絞り込みます。指定したすべての条件に一致する必要があります。
4. **Create Webhook** を選択します。署名用シークレットが表示されるのは一度だけです。ダイアログを閉じる前に、受信側の設定に保存してください。
5. 条件に一致するエージェントにメッセージを送信し、実行が選択した状態のいずれかに達するのを待ちます。
6. Webhook の **Deliveries** を開き、一覧を更新してステータスとペイロードを確認します。受信側で、同じ `webhook-id` の通知が検証され、受理されたことを確認します。

エンドポイント、イベント、条件、署名用シークレットを変更するには、**Configuration → Edit** を使います。シークレット欄を空のままにすると、現在の値が維持されます。購読の有効化、無効化、削除もできます。編集内容は今後の通知に適用されます。キュー内の配信は、保存済みの URL、ペイロード、シークレットを引き続き使います。購読を削除すると、保留中の配信が破棄されます。すでに送信されたリクエストは、引き続き受信側に届くことがあります。別の管理者が先に購読を編集した場合は、現在のバージョンを読み込み、保持されている自分の編集内容を確認してから保存します。

### API で作成する

`AGENT` に既存のエージェント ID、`WEBHOOK_URL` に受信側の HTTPS URL を設定します。このリクエストには管理者キーを使います。

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/subscriptions" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"name\": \"Run outcomes\", \"url\": \"$WEBHOOK_URL\",
       \"kinds\": [\"run.completed\", \"run.failed\", \"run.waiting\"],
       \"filter\": {\"agent_id\": \"$AGENT\"}}"
```

返された購読 ID と署名用シークレットを保存します。`signing_secret` を省略すると、Service が 32 バイトの乱数からシークレットを生成します。シークレットを指定する場合は、`whsec_` の後に 24〜64 バイトを標準の Base64 でエンコードした値を続けます。それ以外の形式では `invalid_argument` が返ります。シークレットが返るのは作成時だけです。

アプリケーションが必要とするイベントを `kinds` に指定します。

| イベントの分類     | 種類                                                                                                                                                           |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 実行               | `run.accepted`, `run.running`, `run.waiting`, `run.completed`, `run.failed`, `run.cancelled`                                                                   |
| 実行試行           | `run_attempt.leased`, `run_attempt.running`, `run_attempt.succeeded`, `run_attempt.yielded`, `run_attempt.failed`, `run_attempt.cancelled`                     |
| スケジュール       | `schedule.enabled`, `schedule.paused`, `schedule.completed`, `schedule.archived`                                                                               |
| スケジュールの発生 | `schedule_occurrence.submitted`, `schedule_occurrence.skipped`, `schedule_occurrence.failed`, `schedule_occurrence.cancelled`, `schedule_occurrence.completed` |

`filter` には `agent_id`、`session_id`、`thread_id`、`schedule_id` を指定できます。指定したすべての ID がイベントに含まれ、かつ一致する必要があります。スケジュールのフィルターは、実行や実行試行に記録された生成元のスケジュールでも照合します。スケジュールだけのイベントは、スレッドのフィルターに一致しません。

スケジュールでは、[スケジュールの処理と実行の完了](schedules.md#read-the-result)を区別してください。一時停止した状態でスケジュールを作成してもイベントは発生しません。有効な状態で作成すると `schedule.enabled` が発生します。同じスケジュールコマンドを変更せずに再試行しても、状態遷移の通知は重複しません。過去のイベントの再送や遡及配信は行われません。

`PATCH /api/v1/subscriptions/{id}` は、名前、URL、イベントの種類、フィルター、`enabled`、`signing_secret` を変更します。`DELETE` は購読を削除します。どちらにも購読の現在のバージョンに対応する `If-Match` が必要です。ワークスペースあたりの購読数の上限は `control.subscriptions` で、デフォルトは 32 件です。

### 予算アラート

**Settings → Webhooks** で、**Budget warning**（`budget.warning`）、**Budget exceeded**（`budget.exceeded`）、またはその両方を選択イベントに追加します。1 回の利用量集計で両方のしきい値を一度に超えた場合、Service は超過イベントだけを送信します。ペイロードには、対象の予算とリセット期間、観測された金額、料金未算出のリクエスト数が含まれます。ワークスペースとサービスアカウントのアラートも受信するには、Agent フィルターを空欄にします。設定方法は[定期予算](monitoring.md#set-a-recurring-budget)を参照してください。

### ペイロードと署名

通知はすべて JSON を送る `POST` です。実行イベントの形式は次のとおりです。以下の ID は例示用です。

```json
{
  "id": "obx_...",
  "type": "run.completed",
  "occurred_at": "2026-09-24T08:00:00+00:00",
  "workspace_id": "ws_...",
  "run": {"id": "run_...", "session_id": "sess_...", "thread_id": "thread_...", "agent_id": "ap_...",
          "agent_revision_id": "apr_...", "status": "completed", "trigger": "input", "wait_reason": null,
          "failure": null, "schedule_origin": null},
  "attempt": null
}
```

イベントから状態遷移を特定します。実行の状態、受け付け時のオプション、結果が必要になったら、ワークスペースの読み取り権限で API を使って実行を取得します。実行試行のイベントでは、`attempt` に `id`、`number`、`status`、`start_reason`、`yield_reason`、`failure` が入ります。失敗した試行を再試行すると、同じ実行が `accepted` に戻り、固有の ID と失敗した試行を含む新しい `run.accepted` が配信されます。これらは別々の状態遷移なので、実行 ID とイベントの種類の組み合わせで重複排除しないでください。

待機状態になった実行の履歴は確定し、その状態は待機のまま残ります。再開すると新しい ID を持つ後続の実行が作成されます。待機通知を受けて処理を進める前に、スレッドとその最新の実行を取得してください。

スケジュールのイベントでは、`run` と `attempt` に代わって、`id`、`session_id`、`agent_id`、`name`、`state`、`pause_reason`、`version` を持つ `schedule` が入ります。スケジュールの発生イベントでは `occurrence` が入ります。これは識別子、ステータスや理由、完了に関するフィールドを含む簡潔な履歴レコードで、入力のスナップショットは含みません。完了時は `execution_outcome`、`completion_run_id`、`completed_at` が含まれます。すべての分類に共通するフィールドは `id`、`type`、`occurred_at`、`workspace_id` です。スケジュールから生成された実行には `run.schedule_origin: {schedule_id, occurrence_id}` が含まれます。

通知は [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks) 対応のライブラリで検証します。受信したボディをバイト単位でそのまま、次のリクエストヘッダーと一緒に検証処理に渡します。

| ヘッダー            | 意味                                                                                                                                                               |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `webhook-id`        | 配信 ID。ペイロードの `id` と同じ値です。処理の重複排除に使います。                                                                                                |
| `webhook-timestamp` | 署名時刻。Unix 時間の秒単位です。                                                                                                                                  |
| `webhook-signature` | `v1,` に続けて、`{webhook-id}.{webhook-timestamp}.{body}` の HMAC-SHA256 を Base64 でエンコードした値。HMAC のキーには Base64 デコードしたシークレットを使います。 |

`standardwebhooks` パッケージをインストールした Python の受信側では、次のような関数で検証できます。

```python
from standardwebhooks import Webhook


def verify_event(secret: str, headers: dict[str, str], body: bytes) -> dict:
    return Webhook(secret).verify(body, headers)
```

イベントを処理する前にこの関数を呼び出します。HTTP フレームワークでは、`WebhookVerificationError` を `4xx` レスポンスに変換します。検証後は `webhook-id` で重複を排除し、処理対象のイベントとして永続化したうえで `2xx` を返します。検証前にボディを再シリアライズしないでください。受信側の時計は同期しておいてください。検証処理は時刻の差が 5 分を超えるタイムスタンプを拒否します。

### 配信と再試行

Service は状態遷移と同時に、条件に一致する配信を永続化し、失敗時は上限の範囲内で再試行します。配信順序は保証されず、重複する場合もあります。受信側に届かないまま `dead` になることもあります。`control.webhook_timeout`（デフォルトは 10 秒）以内に `2xx` が返れば配信成功となります。リダイレクトには従いません。受信側がイベントを受理した後にタイムアウトすることもあるため、再試行のリクエストにも同じ重複排除の処理を適用してください。

リクエストに失敗すると、待機時間を最大 2 秒、4 秒、8 秒、…と増やす指数バックオフで再試行します。待機時間には 20% のジッターがあり、上限は 1 時間です。試行回数の上限は `outbox.by_kind.webhook.max_attempts` で決まり、未設定の場合は `outbox.defaults.max_attempts`（デフォルトは 12 回）が使われます。上限に達した配信は `dead` になります。

`GET /api/v1/subscriptions/{subscription_id}/deliveries` または Console の **Deliveries** を確認します。レコードは新しい順に並び、ステータス（`pending`、`delivered`、`dead`）、試行回数、最後のエラー、ペイロードが含まれます。個別の配信を取得するには、一覧のパスに `/{delivery_id}` を付けます。

受信側の問題を解消したら、再試行可能な `dead` の配信について **Retry delivery** を選択するか、`POST /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}/redeliver` を呼び出します。`202` は、試行回数の上限をリセットし、元の ID、URL、ペイロード、シークレットを引き継いで、再試行がキューに登録されたことを示します。配信をもう一度取得して結果を確認してください。

結果が確定した配信レコードは、デフォルトでは配信成功から 1 日間、`dead` になってからは 14 日間保持されます。保持期間は Webhook のアウトボックスポリシーで設定できます。

既存のデプロイをアップグレードする場合は、[Webhook の署名](upgrade-notes.md#webhook-signatures)を確認してください。
