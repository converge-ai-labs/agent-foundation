---
title: Realtime API（Alpha）
description: OpenAI、Azure OpenAI、Gemini Live、xAI のネイティブ音声会話を、Service で WebRTC または WebSocket PCM を使って開始します。
---

Service Realtime は、リアルタイム会話にネイティブ対応したモデルを使うエージェントにクライアントを接続します。音声とテキストは同じ会話に含まれ、エージェントのツールと履歴を共有します。API は **Alpha** です。クライアントはフィールドやイベント種別が追加されても動作するようにしてください。

## 会話を開始する

リアルタイム通話 API を備えた[モデル](models.md)をエージェントのプライマリモデルに選びます。バックエンドでは `run` 権限を持つ[ワークスペースの API キー](connect-application.md)を使います。利用できる機能を取得してから、使い捨てのチケットをリクエストします。

```bash
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime?agent_id=$AGENT_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"

curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime/sessions" \
  -H "Authorization: Bearer $A13N_API_KEY" -H 'Content-Type: application/json' \
  -d "{\"agent_id\":\"$AGENT_ID\",\"transport\":\"websocket\"}"
```

チケットを作成する前に、`can_start` と `transports` を確認します。可用性を確認するレスポンスには、PCM のサンプルレート、設定された最大通話時間、モデルが手動の割り込みに対応するかどうかも含まれます。選択したモデルが画像添付に対応するかどうかは、`accepts_images`、`supported_image_types`、`max_images_per_input` で確認します。

音声や画像を扱うクライアントには、チケットのレスポンスだけを渡します。`expires_in`（30 秒）以内に Service のオリジン上の `websocket_path` に接続し、チケットを使用します。プロトコルとチケットは、その順に指定します。

```js
const endpoint = new URL(ticket.websocket_path, serviceOrigin);
endpoint.protocol = endpoint.protocol === "https:" ? "wss:" : "ws:";
const socket = new WebSocket(endpoint, [ticket.subprotocol, ticket.ticket]);
socket.binaryType = "arraybuffer";
socket.onmessage = ({ data }) => {
  if (typeof data !== "string") return; // Play PCM at audio_output_hz.
  const event = JSON.parse(data);
  if (event.type === "ready") {
    socket.send(JSON.stringify({ type: "text", text: "What can you do?" }));
  }
};
```

チケットには `session_id`、`thread_id`、`run_id` が含まれます。`accepted` フレームは実行が作成されたことを示します。テキストやメディアは `ready` を待ってから送信します。チケットで接続する場合、別途開始フレームを送る必要はありません。通話を切るには `{"type":"stop"}` を送信し、ローカルのメディア処理を直ちに停止します。`sealed` で実行の最終ステータスを確認できます。先に接続が切れた場合は、再接続する前に `GET /api/v1/runs/{run_id}` を呼び出して状態を確認します。

## 会話を続ける・分岐する

チケットのリクエストに `agent_id` を含め、どの時点から通話を始めるかを指定します。

| 目的                   | チケットのリクエストフィールド                                                                                                                                                                                                      |
| ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 新しい会話を始める     | `thread_id` と `fork_run_id` を省略します。冒頭のテキストには `draft`、セッションのメモリ設定には `memory`、スレッドの初期マウントには `memories` と `environments` を使います。                                                    |
| 会話を続ける           | スレッドが開いていてアイドル状態になったら、既存の `thread_id` を渡して保存済みの履歴から再開します。可用性の確認時にもこの ID を指定します。                                                                                       |
| 過去の通話から分岐する | 結果が確定したリアルタイム実行の ID を `fork_run_id` として渡し、元の `agent_id` も指定します。分岐先では同じセッション内に新しいスレッドが作成され、履歴、エージェントのリビジョン、実行オプションを分岐元の実行から引き継ぎます。 |

アイドル状態のスレッドでは、通常のテキスト実行とリアルタイム通話を切り替えられます。通話時は、リアルタイム対応のプライマリモデルを持つリビジョンを選ぶか、チケットのリクエストで `options.overrides.model` にリアルタイムモデルのキーを指定します。モデルを上書きする場合は、可用性を確認するクエリの `model` にも同じキーを指定します。[通常のテキスト実行](agents-and-runs.md#submit-a-message)に戻すときは、リアルタイム用ではないモデルを選びます。WebSocket で入力をテキストまたは対応画像にし、応答を音声で受け取るには `audio: false` を指定します。WebRTC では音声入力が必要です。

## 音声通話に画像を添付する

通話の前でも通話中でも、テキストの有無にかかわらず画像を添付できます。選択したモデルが対応している場合、Console に添付の操作が表示されます。

- OpenAI Realtime と Azure OpenAI Realtime：1 メッセージあたり JPEG または PNG を最大 4 枚添付できます。
- Gemini Live：1 メッセージあたり JPEG を 1 枚添付できます。テキスト入力のターンが参照できるのは、最新のフレームだけです。
- NexusHub Live — メッセージごとに JPEG 画像を 1 枚送信できます。
- OpenAI GPT-Live と Grok Voice：添付には対応していません。GPT-Live アダプターは、入力された質問と画像を画像処理用のバックエンドにまとめて送信しません。

画像は 1 枚につき最大 4 MiB です。デプロイ先のアップロード制限も適用されます。

API クライアントは、`GET /api/v1/realtime` から `accepts_images`、`supported_image_types`、`max_images_per_input` を読み取ります。各ファイルを `POST /api/v1/uploads` でアップロードし、`POST /api/v1/assets` でアセットにします。冒頭の入力に添付するアセットの ID は、チケットの `draft_asset_ids` に指定します。通話中は、WebSocket で `{"type":"input","text":"What do you see?","asset_ids":["ast_…"],"respond":true}` を送信します。画像だけのメッセージでは `text` を省略します。`respond` のデフォルトは `true` です。返信を要求せずに入力を追加するには、`false` を指定します。テキストフィールドは最大 8,192 文字です。`recoverable: true` を伴う `invalid_argument` フレームは入力が拒否されたことを示します。再接続せずに入力を修正できます。

## プロバイダーとトランスポートを選ぶ

| モデル API        | プロバイダー          | 音声トランスポート    | PCM 入力／出力 | Service での検証方法                           |
| ----------------- | --------------------- | --------------------- | -------------- | ---------------------------------------------- |
| `openai.realtime` | OpenAI Realtime       | WebRTC、WebSocket PCM | 24 / 24 kHz    | 上流アダプターと決定的なテスト                 |
| `openai.live`     | OpenAI GPT-Live       | WebRTC、WebSocket PCM | 24 / 24 kHz    | 上流アダプターと決定的なテスト                 |
| `nexushub.live`   | NexusHub GPT-Live 1.2 | WebSocket PCM         | 24 / 24 kHz    | ローカル WebRTC ループバックと模擬ゲートウェイ |
| `azure.realtime`  | Azure OpenAI Realtime | WebRTC、WebSocket PCM | 24 / 24 kHz    | 上流アダプターと決定的なテスト                 |
| `google.realtime` | Google Gemini Live    | WebSocket PCM         | 16 / 24 kHz    | 上流アダプターと決定的なテスト                 |
| `xai.realtime`    | xAI Grok Voice        | WebSocket PCM         | 24 / 24 kHz    | 上流アダプターと決定的なテスト                 |

表は、模擬トランスポートと模擬アダプターを使った検証を示しています。プロバイダーへの実際の接続結果は含まれません。デプロイ予定のモデルとトランスポートは、お使いのプロバイダーの認証情報で検証してください。

- **WebSocket PCM：** モノラル、符号付き 16 ビット、リトルエンディアンの PCM をバイナリフレームで送受信します。入力フレームには途中で分割されていないサンプルを格納し、1 フレームあたり最大 16 KiB に収めます。収録音声は `ready.audio_input_hz` にリサンプリングし、出力は `ready.audio_output_hz` で再生します。旧エイリアスの `ready.audio_hz` は常に出力を指します。手動で割り込む操作を提供するかどうかは `ready.supports_interruption` で判断します。
- **WebRTC：** 音声専用の `RTCPeerConnection` を作成します。チケットの `ice_servers` で STUN または TURN の設定を受け取れます。ブラウザー用の設定を組み立てるときは、任意のユーザー名や認証情報が指定されていない項目を省略します。WebSocket 接続が受理されてから 10 秒以内に、ローカル SDP を `{"type":"offer","sdp":"…"}` として送信し（最大 32,768 文字）、`answer.sdp` を適用します。`ready` を受信し、ピア接続が確立してから音声を開始します。ブラウザーは、Service が報告する PCM のサンプルレートとは別にメディア形式をネゴシエートします。

以下の制限は直接接続に適用されます。NexusHub Live は別途設定します。 プロバイダーの認証情報は Service 内に保持されます。公式エンドポイントの `api.openai.com`、`api.x.ai`、`generativelanguage.googleapis.com`、または `*.openai.azure.com` 上の Azure OpenAI の `resource_endpoint` を使います。認証にはプロバイダーの API キーを使います。OpenAI ではデフォルトの Bearer 認証を使います。リアルタイム通話では、カスタムゲートウェイ、追加ヘッダー、セッションアフィニティ用のヘッダーには対応していません。Azure と Gemini では `base_url` を設定せず、Azure は `resource_endpoint`、Gemini はデフォルトのエンドポイントを使います。

### NexusHub Live

NexusHub で `gpt-live.v1` の `POST /v1/live/tasks` と `POST /v1/chat/completions` を利用できるようにし、同じトークンに両方の権限を付与します。Control と Worker で `providers.nexushub_live_base_url = "https://gateway.example.com/v1"` のホスト名を実際の値に置き換えて設定します。未設定の場合、連携は無効です。Worker から HTTPS ゲートウェイとチケットに記載された WSS シグナリングサービスへの接続、および WebRTC の接続先への UDP 通信を許可してください。

**モデル → モデルを追加** で、ベース URL が設定値と完全に一致する `openai` タイプの互換プロバイダーを選びます。Bearer 認証を選択し、API キー欄に NexusHub トークンを入力します。追加ヘッダーやセッションアフィニティは設定しません。**NexusHub GPT-Live 1.2**（`nexushub.live`）を選び、`live-ability+vision-planner` のように、Live の能力キー、`+`、画像認識と関数呼び出しに対応する Chat Completions モデル名の順に入力します。保存したモデルをエージェントに指定します。チケット発行前に `can_start` と通話時間の上限を確認します。上限は 270 秒とデプロイ先の設定値のうち短い方です。

WebSocket PCM を使うと録音と再生を同時に行えます。画面共有では `{"type":"input","asset_ids":["ast_…"],"respond":false}` メッセージごとに既存の JPEG アセットを 1 枚指定して連続送信します。Worker は最新の画面を送信専用の WebRTC 映像トラックで転送します。フレームごとのアップロードでストレージ使用量と遅延が増えます。Computer のデスクトップを接続すると、Worker は応答を求めずに画面を直接送信できます。クライアントと Service の間では生の映像トラックをネゴシエートしません。

GPT-Live は委任した処理を ID で識別します。Worker は直近の文字起こし、最新の JPEG 画像（ある場合）、エージェントの指示、利用可能なツールの定義を同じゲートウェイの別のモデルに送ります。このモデルは委任ごとに 1 件のツール呼び出しを提案できます。エージェントは引数を検証して必要な承認を得た後、ツールを実行し、テキスト結果を音声セッションに返します。両モデルで料金が発生する場合があります。両方への画面と会話の共有がデータポリシーで許可されていることを確認してください。

## 字幕、ツール実行の承認、割り込みを処理する

- **字幕：** `transcript` フレームを使い、`message_id` と `role`（`user` または `assistant`）ごとに字幕を更新します。表示中の文字列は `text` で置き換えます。`final: true` は文字起こしが確定したことを示します。通話後は、[実行の表示用アイテム](stream-and-read-results.md#results)から保存済みの文字起こしを読み取ります。
- **ツール実行の承認：** `approval_required` からツールの `name` と `arguments`（文字列）を表示します。承認するには `{"type":"approval","call_id":"…","approve":true}` を返し、拒否するには `approve` を `false` にします。判断を送信した後、または対象の `call_id` の `approval_expired` を受信した後は、承認ダイアログを閉じます。接続が終了したらすべての承認ダイアログを閉じ、記録されたツールの結果を見て何が実行されたかを確認します。
- **PCM 再生への割り込み：** ローカルで破棄するフレームも含め、出力バイナリフレームごとに、ゼロからのバイトオフセットを追跡します。出力に欠落があった後は、`playback_position.offset` が次のフレームの開始オフセットを示します。割り込み時は再生を止め、キューに残った音声を破棄してから `{"type":"interrupt","played_bytes":6000}` を送信します。これは、例えば 4,800 バイト目から始まるフレームのうち、デバイスが 1,200 バイトを再生した場合です。`interrupted` を待ってから新しい音声を再生します。切り詰めに対応するモデルは、この位置を使って再生済みの部分を保持します。
- **WebRTC 再生への割り込み：** ローカルの再生をミュートし、`{"type":"interrupt"}` を送信します。新しい発話の `playback_start` でミュートを解除します。プロバイダーが割り込み前の応答を続ける場合（GPT-Live など）は、`playback_end` で解除します。`interrupted` フレームは割り込みが処理されたことを示します。サーバーが発話の開始を検知したときや、プロバイダーから割り込みを受け取ったときには、サーバーの `barge_in` に応じてクライアントが対処できます。手動の割り込みボタンを表示するかどうかは、`ready.supports_interruption` で判断できます。

## 制限とエラーに対処する

チケットには、適用される `max_duration_seconds` が含まれます。リクエストでこのフィールドを省略するとサーバーの上限（デフォルトは 30 分）が使われます。指定する場合は、30 秒以上、サーバーの上限以下にします。タイマーはプロバイダーへの接続が開いた時点で始まります。上限が 60 秒を超える場合は、`remaining_seconds: 60` を含む `limit_warning` が一度送信されます。Service はデフォルトで、会話に 5 分間動きがなければ通話を終了します。発話、テキスト、ツールの処理、承認の判断はアクティビティに含まれます。フォアグラウンドでのツール処理中や、承認への応答を待っている間は、アイドルタイムアウトの判定が一時停止されます。運用側で `worker.realtime_idle_seconds` を `0` に設定すると、アイドルタイムアウトを無効にできます。適用できる場合は、`options.max_usage.requests` でモデルへのリクエスト数に上限を設定します。

`ending` は、Service が実行を保存している間、クライアントに収録と再生を止めるよう通知します。`sealed.status`、存在する場合は `sealed.reason`、エラーフレームの `code` を確認します。ロールアウト中は、`code: "worker_draining"` を含む `draining` フレームにも注意してください。

| コードまたは理由                               | クライアントの操作                                                                                                            |
| ---------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `duration_limit`, `idle_timeout`               | 実行は `completed` として終了しました。再開するには、同じスレッドで新しい通話を開始します。                                   |
| `usage_limit_exceeded`, `authority_revoked`    | 予算やアクセス権限が変わるまで待ってから、通話を開始します。                                                                  |
| `invalid_argument`                             | リクエストまたはフレームを修正します。エラーフレームに `recoverable: true` が含まれる場合は、同じ接続のまま入力を修正します。 |
| `realtime_transport_failed`, `worker_draining` | 実行とスレッドを確認し、バックオフを挟んで新しいチケットを取得します。                                                        |
| `realtime_unavailable`                         | 可用性と、Service またはプロバイダーが応答できる状態かどうかを再確認します。                                                  |
