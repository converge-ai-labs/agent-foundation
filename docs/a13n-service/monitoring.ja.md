---
title: 監視とトラブルシューティング
description: Service から Prometheus メトリクスと OpenTelemetry トレースをエクスポートし、HTTP リクエスト ID をワーカーの実行と照合します。ワークスペースの使用量とコストも確認できます。
---

| 確認したいこと                                            | 確認先                                                           |
| --------------------------------------------------------- | ---------------------------------------------------------------- |
| HTTP リクエストや実行が失敗した理由は何ですか？           | [リクエストや実行の問題を調べる](#troubleshoot-a-request-or-run) |
| ワーカーの処理が追いつかず、キューが滞留していませんか？  | [Prometheus メトリクス](#metrics)                                |
| エージェントの試行中に何が起きましたか？                  | 試行の[トレース](inspect-runs.md#traces)                         |
| トークンをいくつ消費し、何ドルかかりましたか？            | [ワークスペースの使用量](#usage)                                 |
| サンドボックスの CPU、RAM、ディスクが不足していませんか？ | [環境の監視](environment-monitoring.md)                          |

## リクエストや実行の問題を調べる

1. レスポンスから `X-Request-Id`（`error.request_id`）をコピーし、`control` のログで `request_id` を検索します（`Request finished`、`Run accepted`）。
2. `control` と `worker` のログを `run_id` で追跡し（`Run accepted` → `Attempt claimed` → `Attempt ended` → `Run sealed`）、`GET /api/v1/runs/{run_id}` の結果を確認します。
3. トレースを設定している場合は（[トレースの設定](configuration.md#logs-metrics-and-traces)を参照）、`GET /api/v1/runs/{run_id}/attempts/{attempt_id}/trace` の結果を確認します。
4. Webhook やメールが遅延している場合は、ログで `Outbox`（`outbox_id`、`kind`）を検索して、[Outbox の処理容量](operations.md#outbox-retention-and-capacity)を確認します。

`service.toml` で、標準出力への JSON ログ（既定）またはローテーションするログファイル（`telemetry.log_file`、`log_file_max_mb`、`log_file_backups`）を設定します。

トレースバックエンドでは、`a13n.observation.metadata.agent_id` が Service の実行を所有するエージェントを、`a13n.observation.metadata.agent_revision_id` がその実行の受け付け時に選ばれた公開済みリビジョンを示します。インラインの子スパンには、その実行とエージェントとの紐づけが引き継がれます。個別に受け付けられた子の実行には、それぞれの実行元エージェントが記録されます。動的スナップショットを使う実行には実行元エージェントの ID が残り、公開済みリビジョンのフィールドは省略されます。保存済みのトレースにはこれらの追加属性がないことがありますが、従来どおりの方法で検索できます。

## メトリクス

`server.port` とは別のポートで非公開の Prometheus リスナーを有効にし、**すべての `control` と `worker` のレプリカ**からメトリクスをスクレイピングします（Grafana のダッシュボードとアラートは [`deploy/monitoring`](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/monitoring)を参照）。

```toml
[telemetry]
metrics_port = 9464
```

| 監視項目                            | 主な Prometheus メトリクス                                                                                 |
| ----------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| HTTP のレイテンシとエラー           | `http_server_request_duration_seconds`（`a13n_request_kind="api"`）                                        |
| 実行のスループット                  | `a13n_runs_accepted_total`、`a13n_runs_sealed_total`                                                       |
| ワーカーの飽和状態                  | `a13n_worker_slots`（`free`/`busy`）、`a13n_attempt_queue_wait_seconds`、`a13n_attempt_duration_seconds`   |
| キューの滞留                        | `a13n_backlog_size`、`a13n_backlog_oldest_age_seconds`（情報の鮮度は `a13n_backlog_updated_seconds`）      |
| Outbox とバックグラウンドの定期処理 | `a13n_outbox_deliveries_total`、`a13n_outbox_backlog_alert`、`a13n_outbox_dead`、`a13n_sweep_passes_total` |

インストール済みの App プラグインも、同じリスナーでカスタムの OpenTelemetry メトリクスを公開できます（[カスタムメトリクスを報告する](app-plugins.md#report-custom-metrics)を参照）。

### Realtime の処理容量と稼働状況

ワーカーのレプリカごとに `worker.realtime_slots` を設定します（既定値は 8）。Realtime のスロットプールはバッチ処理用のスロットから独立しています。ローリングアップデート中も、予想される通話の開始数に見合う空きスロットを確保します。同じ `[worker]` 設定で、ワークスペースごとの受付上限を指定します。

| 上限                      | 既定値 | カウント対象                                                               |
| ------------------------- | -----: | -------------------------------------------------------------------------- |
| `realtime_call_limit`     |     32 | 受け付け済みおよび実行中の Realtime 通話（WebSocket と WebRTC の合計）     |
| `realtime_pcm_limit`      |      8 | 受け付け済みおよび実行中の WebSocket 通話（Service 経由で PCM を中継可能） |
| `realtime_accepted_limit` |     16 | 受け付け済みでワーカーの割り当てを待つ Realtime 実行                       |
| `realtime_ticket_limit`   |    128 | 発行済みで未使用かつ有効期限内の接続チケット                               |

Redis の接続数を見積もるときは、Service プロセスごとに最大 128 接続の専用 Realtime クライアントプールを見込んでください。Realtime の開始後に使う 2 つの共有 Pub/Sub サブスクリプションもこの枠に含まれます。接続枠が埋まると、処理は最大 `redis.timeout` まで接続が空くのを待ちます。通常の Redis クライアントも含め、全レプリカ分の接続数を計算します。通話 1 件につき Redis の制御用 Stream を最大 2 本使い、それぞれ最大 512 エントリーを保持します。同時通話数のピーク、通常時とピーク時の制御フレームサイズ、終了後も Stream の期限切れを待つ直近 40 秒以内の通話を考慮して、メモリを見積もります。PCM は Pub/Sub を経由し、プロセス内の上限付きバッファーを使います。WebRTC の音声は直接プロバイダーに送られます。想定する同時実行数で負荷テストを行い、Redis の接続数とメモリ使用量の両方を確認してください。

| Prometheus メトリクス                       | 用途                                                                                                                                     |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `a13n_worker_realtime_slots`                | Realtime スロットの空き数と使用中の数（`state`）。全ワーカーで合計します。                                                               |
| `a13n_realtime_connections_active`          | `transport` 別に開いているシグナリング用 WebSocket。WebRTC のシグナリングも含みます。                                                    |
| `a13n_realtime_handshakes_duration_seconds` | 接続受け付けから `ready` までのレイテンシとハンドシェイク結果（`transport`、`result`）。失敗率とタイムアウト率には `_count` を使います。 |
| `a13n_realtime_calls_ended_total`           | `transport` と `reason` 別のシグナリング接続の終了数。                                                                                   |
| `a13n_realtime_pcm_discontinuities_total`   | `direction`（`ingress` または `egress`）別に検出した PCM の欠落数。                                                                      |
| `a13n_realtime_control_overflows_total`     | `side`（`control` または `worker`）別の、順序付き制御メッセージの欠落とキューのオーバーフロー。                                          |
| `a13n_realtime_orphan_hangups_total`        | `result` 別の孤立した WebRTC 通話の終了処理の試行数。                                                                                    |

まずは運用（Operations）ダッシュボードと、処理容量および実行のプリセットに含まれる任意の Realtime アラートを使います。ハンドシェイクの失敗が増えた場合は、容量を増やす前に空きスロット数、ハンドシェイクのタイムアウト、制御キューのオーバーフローを比較します。`abandoned` は別に追跡してください。クライアント側の起動期限を過ぎてソケットを閉じたケースも含まれます。孤立した通話の終了処理が継続的に失敗する場合は、プロバイダーへの接続や終了処理に使う認証情報を確認します。

## 使用量

トークンの合計、キャッシュ率、米ドル建てのコストは、Console の **Insights → Usage** で確認できます（ワークスペース管理者はメンバー単位で絞り込めます）。API から取得する場合は、RFC 3339 形式の半開区間 `[start, end)`（最大 366 日）を指定します。

```sh
curl --get "${A13N_SERVICE_URL%/}/api/v1/usage/overview" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  --data-urlencode "start=$START" \
  --data-urlencode "end=$END" \
  --data-urlencode "timezone=UTC"
```

`/api/v1/usage/agents`、`/api/v1/usage/models`、`/api/v1/usage/members`（`admin` が必要）から、内訳をページ単位で取得できます。実行、スレッド、セッションごとの集計には `GET /api/v1/usage` を使います（[実行を確認する](inspect-runs.md#usage)を参照）。

### 定期予算を設定する

ワークスペース管理者は、**Insights → Usage → Budgets** で **New budget** を選び、対象のワークスペース、エージェント、またはサービスアカウントに、米ドルまたはトークン数で上限を設定できます。日次または月次の周期、タイムゾーン、リセット時刻を指定します。月次の場合は、毎月 1 日から 28 日までのいずれかの日にリセットできます。

上限に達しても作業を受け付ける場合は **Notify only** を、記録された累計が上限に達した時点で新規実行を止める場合は **Block and notify** を選びます。事前警告のしきい値は任意です。外部エンドポイントへの通知には[予算の Webhook](webhooks.md#budget-alerts)を使います。米ドル建ての予算には価格が判明しているモデルのコストを計上します。価格が設定されていないリクエストは引き続き受け付けられ、予算ビューに別枠で表示されます。

予算画面には、次の自動リセットの正確な日時がローカル時刻で表示されます。すぐにブロックを解除するには、上限を引き上げるか、**Reset current period** を選びます。手動リセットではカウンターが 0 になり、使用履歴と次回のリセット日時はそのまま残ります。処理が同時に受け付けられるとカウンターが上限を超えることがあるため、実際の使用量は画面の進捗表示で確認してください。

HTTP API では `/api/v1/budgets` で予算を操作できます。変更、削除、リセットを送信する前に予算の `ETag` を読み取り、`If-Match` に指定します。ワークスペース管理者はサービスアカウントの予算を参照でき、すべての種類の予算を管理できます。

<span id="bind-and-verify-an-environment"></span> <span id="system-information-and-resource-monitoring"></span>
