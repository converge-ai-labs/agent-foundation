---
title: アプリケーションを連携する
description: ワークスペースの API キー、公式 SDK、HTTP API を使って、Service のマネージド AIエージェントをバックエンドに組み込みます。冪等性キーを使った再試行や、ユーザーの承認後に実行を再開する手順も紹介します。
---

動作確認済みの Service エージェントにバックエンドを接続するには、**Service URL**、**エージェント ID**、ワークスペースの **API キー**（`runner` 以上）が必要です。本番アプリケーションでは[サービスアカウント](identity.md#service-accounts)を使い、キーはサーバー側で管理してください。

## 認証情報を設定する

Console でエージェントのメニューを開き、**Connect to app** をクリックします。`A13N_SERVICE_URL` にデプロイ先のベース URL、`A13N_AGENT` にエージェント ID を設定します。ワークスペースの API キーを作成または選択し、`A13N_API_KEY` としてバックエンドに渡します。

リアルタイムの音声には [Realtime API（Alpha）](realtime.md)を使います。バックエンドはワークスペースの API キーを使って使い捨てチケットを取得し、そのチケットをクライアントに渡します。

## SDK を使う

次の例を `call_agent.py` として保存し、`uv run --python 3.13 --with 'a13n==1.0.0' call_agent.py` を実行します。TypeScript、Go、Rust については、[SDK のクイックスタート](sdks.md#choose-a-client)を参照してください。

```python title="call_agent.py"
import asyncio
import os
from a13n import Client

async def main():
    async with Client() as client:
        run = await client.agents(os.environ["A13N_AGENT"]).run("Name two colors.")
        print(run.output if run.status == "completed" else run.status)

asyncio.run(main())
```

`run.thread_id` を保存しておくと、Console の **Sessions** で会話を探せます。同じ会話を続けるには、次の `agent.run(...)` 呼び出しに `thread=run.thread_id` を渡します。

## 待機状態の結果を処理する

`run.status == "waiting"` の場合は、Python で `run.pending_approvals` と `run.pending_calls` を確認します。ユーザーによる承認・拒否の判断、またはクライアント側のツール実行結果を集めます。`tool_call_id` をキーとする回答のマップにすべての結果をそろえ、`await client.runs(run.id).resume(answers)` に渡します。返されたハンドルで `await successor.result()` を呼び出します。

HTTP で直接呼び出す場合は、`approvals` と `calls` のマップを新しい `Idempotency-Key` とともに[再開エンドポイント](agents-and-runs.md#resume-a-waiting-run)に送ります。

## HTTP API に直接接続する

上で説明した環境変数を設定したら、`curl`、`jq`、`uuidgen` を使ってメッセージを送信します。応答を受け取れずに再試行するときは、`Idempotency-Key` とリクエストボディを一切変更せずに再送します。

```sh
MESSAGE_KEY=$(uuidgen)

curl --fail-with-body -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$A13N_AGENT\",\"input\":{\"content\":[{\"type\":\"text\",\"text\":\"Name two colors.\"}]}}" \
  > submitted.json

THREAD_ID=$(jq -r '.thread.id' submitted.json)
SESSION_ID=$(jq -r '.thread.session_id' submitted.json)
ENTRY_ID=$(jq -r '.entry.id' submitted.json)
```

受信箱のエントリーのステータスが `consumed` になるまでポーリングします。`failed` または `withdrawn` になった場合は、ポーリングを止めてエントリーの内容を確認します。

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, assigned_run_id}'
```

エントリーが `consumed` になったら、その `assigned_run_id` を `RUN_ID` に設定します。実行のステータスが `accepted` または `running` の間は、実行をポーリングします。

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, output, pending, failure}'
```

追加のメッセージは、新しい `Idempotency-Key` を付けて `POST /api/v1/threads/$THREAD_ID/inbox` に送信します。進行状況をリアルタイムで受け取るには、[セッションの SSE ストリーム](stream-and-read-results.md#follow-a-session-stream)（`$SESSION_ID`）を購読するか、[Webhook](webhooks.md)を利用します。

組み込みの [Connector イベント](connector-events.md)を使うと、Composio アカウントのイベントを受け取り、エージェントとの会話を直接開始できます。
