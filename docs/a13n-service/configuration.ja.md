---
title: Service を設定する
description: service.toml で PostgreSQL、Redis、S3 オブジェクトストレージ、暗号化キーリング、アウトバウンド通信ポリシー、Kubernetes サンドボックス、テレメトリを設定します。
---

Service を設定するには、共有ストレージなどの基盤サービスに接続し、永続的な暗号化キーを用意して、`control` と `worker` の各ロール（または `--role all`）を起動します。すべてのフィールドと既定値については、[設定リファレンス](configuration-reference.md)を参照してください。

## 設定の読み込み元と優先順位

設定を `service.toml` に保存し、サブコマンドの**前に** `--config service.toml` を渡します（または `A13N_SETTINGS_FILE` を設定します）。個別のフィールドは `A13N_<SECTION>__<FIELD>`（例: `A13N_WORKER__SLOTS=6`）で上書きできます。マップ、リスト、ネストしたセクションを上書きする場合は、値全体を JSON で指定します（例: `A13N_AUTH__MAIL`）。

```toml
[server]
host = "0.0.0.0"
port = 8000
public_url = "https://agents.example.com"
trusted_proxies = ["10.0.0.0/8"]

[database]
url = "postgresql+psycopg://a13n_service@db.internal:5432/a13n_service"

[redis]
url = "redis://redis.internal:6379/0"

[objects]
backend = "s3"
bucket = "a13n-service-objects"
region = "us-east-1"

[providers]
return_urls = ["https://agents.example.com/connections/callback"]

[telemetry]
log_format = "json"
```

Service を起動し、リクエストを受け付けられる状態か確認します。

```sh
a13n-service --config service.toml run --role all
curl --fail --silent --show-error https://agents.example.com/readyz
```

組織管理者は、**Settings → Organization → General** で安定版のリリースやセキュリティに関する通知を確認できます。オフライン環境にデプロイする場合は、`A13N_CONTROL__UPDATE_NOTICES_ENABLED=false` を設定し、PyPI と GitHub への問い合わせを停止します。

## 必要なインフラストラクチャ

すべてのロール（`control`、`worker`、`all`）で、同じ PostgreSQL、Redis、オブジェクトストレージ、暗号化キーを共有する必要があります。

- **PostgreSQL（`database.url`）:** 状態を永続化します（`postgresql+psycopg://`）。[スキーマのマイグレーション](operations.md#schema-migrations)を参照してください。
- **Redis（`redis.url`）:** ライブ出力ストリーム、起床通知、レート制限、監視処理の調整に使います。
- **オブジェクトストレージ（`objects.*`）:** 単一ホストでは `backend = "local"` と共有の `root` を使い、複数ホストでは `backend = "s3"` を使います。Alibaba Cloud OSS などのプロバイダー向けに、`addressing_style` には `"auto"`、`"path"`、`"virtual"` を指定できます。S3 互換ストレージがストリーミング時のチェックサムトレーラーを拒否する場合は、`AWS_REQUEST_CHECKSUM_CALCULATION=when_required` を設定します。
- **暗号化キー（`encryption.*`）:** 保存した認証情報、トークン、メール内のリンクを AES-GCM で保護します。共有の `encryption.key_file`（`0600`）または明示的なキーリングを使います。

```sh
export A13N_ENCRYPTION__ACTIVE_KEY_ID=primary
export A13N_ENCRYPTION__KEYS="{\"primary\": \"$(openssl rand -base64 32)\"}"
```

キーをローテーションするには、`keys` に新しい ID を追加し、`active_key_id` を切り替えます。既存のレコードを復号できるように、以前のキーは保持してください。

## HTTP サーバー、ID 管理、メール

- **HTTP サーバー（`[server]`）:** `public_url` に外部向けの HTTPS オリジンを設定し、`trusted_proxies` にリバースプロキシの IP アドレスまたは CIDR を列挙します。ロールを分けてデプロイし、ワーカーから内部アドレスで `control` に接続する場合は、`control_url` を使います。
- <span id="identity-and-mail"></span>**ID 管理とメール（`[auth.mail]`）:** 暗号化キーとあわせて SMTP を設定し、招待、パスワードのリセット、メールアドレス変更のリンクをメールで送信できるようにします。

```toml
[encryption]
key_file = "/var/lib/a13n/encryption.key"

[auth.mail]
smtp_host = "smtp.example.com"
smtp_port = 587
smtp_security = "starttls"
sender = "agents@example.com"
```

## アウトバウンドリクエスト

Service から非公開の Ollama、vLLM、Langfuse、MCP サーバー、Webhook に直接接続するには、`providers.private_network_access` を `allow_local` に設定します。既定値は `deny`、対応する環境変数は `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS` です。

Service は既定で、プロバイダー、MCP、Webhook の接続先に HTTPS を要求します。信頼できる内部 HTTP オリジンが必要な場合は、明示的に許可します。

```toml
[providers]
private_network_access = "allow_local"
http_origins = ["http://host.docker.internal:11434"]
```

直接接続では、既知のクラウドメタデータアドレスへのアクセスは常に遮断されます。プロキシ、Envd のワークロード、ブラウザーのサンドボックスには、それぞれのネットワークポリシーが適用されます。[実行ごとのネットワーク設定](execution-options.md#private-network-access)を参照してください。

実行ごとの接続先の許可リストは、`options.configuration.allowed_hosts` で渡せます（[ホストルール](../a13n-harness/context.md#host-rules-and-regular-expressions)を参照）。

### アウトバウンドプロキシ

モデル、MCP、コネクター、Web、Webhook へのアウトバウンド通信には、Service のプロセスやコンテナごとに `http_proxy`、`https_proxy`、`no_proxy` を設定します。ローカルでのデバッグ用に `A13N_OUTBOUND_TLS_VERIFY=false` を明示的に設定した場合を除き、TLS 検証は有効です（[アウトバウンド TLS 検証](../a13n-harness/models.md#outbound-tls-verification)を参照）。

## 実行

各 `worker` は最大 `worker.slots` 件の試行を同時に処理します（既定値は `128`、範囲は `1`～`1024`）。関連する上限は `service.toml` であわせて調整します。

- **ワーカーの試行とリース:** `worker.max_attempts`、`lease_seconds`、`authority_seconds`。
- **委任と受信箱:** `worker.child_depth`、`child_count`、`control.inbox_count`、`inbox_bytes`。
- **保持されるツール実行と正常停止時の処理待ち:** `tool_executions.max_active`（既定値 `64`）、`shutdown_grace_seconds`（`300`）、`finalization_seconds`（`10`）。
- **Realtime 呼び出し:** `[worker]` で専用のワーカースロットとワークスペースごとの受付上限を設定します（[Realtime の処理容量](monitoring.md#realtime-capacity-and-health)を参照）。WebRTC クライアントに STUN または TURN サーバーを通知するには、`control.realtime_ice_servers` を設定します（既定値は空。[設定リファレンス](configuration-reference.md#control)を参照）。
- **プラグイン:** インストール済みの Harness プラグインファクトリを `plugins.keys` で許可します。

### モデル呼び出しの再試行

Service は、上流サービスの一時的な過負荷など、再試行の対象となるモデル呼び出しの中断に対して、現在のワーカー試行の中で再試行します。ワーカーはメインのエージェントとサブエージェントに同じ設定を使います。既定では連続で最大 8 回（初回と最大 7 回の再試行）まで試行できます。最初の再試行までの待機時間は 1～2 秒で、7 回すべての再試行が必要な場合、バックオフの合計は 91～182 秒です。モデルへのリクエストにかかる時間は別途加わります。

再試行の上限と待機時間は `service.toml` で調整します。

```toml
[worker]
model_recovery_max_attempts = 8
model_recovery_backoff_initial_seconds = 2.0
model_recovery_backoff_max_seconds = 60.0
```

フィールドを 1 つだけ上書きするには、`A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS=10` のように対応する環境変数を設定します。待機せずに再試行するには、2 つの待機時間のいずれかを `0` に設定します。試行を 1 回だけにするには、`model_recovery_max_attempts` を `1` にします。両方の待機時間が正の値の場合、初回の待機時間は最大待機時間以下にしてください。指定できる範囲については、[設定リファレンス](configuration-reference.md#worker)を参照してください。

## ログ、メトリクス、トレース

`telemetry.log_level`、`log_format`（`json`）、必要に応じてローテーションする `log_file`、Prometheus がスクレイピングに使う専用の `telemetry.metrics_port` を設定します（[監視](monitoring.md#metrics)を参照）。

| `telemetry.trace_backend` | 必須設定                                                  |
| ------------------------- | --------------------------------------------------------- |
| `none`                    | 既定値（トレース無効）                                    |
| `langfuse` (Bearer)       | `trace_url`、`langfuse_project_id`、`langfuse_secret_key` |
| `langfuse` (HTTP Basic)   | `trace_url`、`langfuse_public_key`、`langfuse_secret_key` |
| `logfire`                 | `trace_url`、`logfire_write_token`、`logfire_read_token`  |

Langfuse の認証方式はどちらか一方を選びます。Service はトレースのエクスポートと検索に同じ認証情報を使います。

必要に応じて、`telemetry.trace_environment` でトレースにデプロイ環境（`deployment.environment.name`）を、`telemetry.trace_release` でリリース（`langfuse.release`）を記録できます。各値は 256 文字以内で、空白以外の文字を 1 文字以上含めてください。

`telemetry.trace_content`（`none`、`standard`、`full`）で、プロンプトとツールのペイロードをどこまでエクスポートするかを設定します。

トレースのエクスポートには gzip を使い、OTLP/HTTP リクエスト 1 件あたりの上限は非圧縮の protobuf データで 16 MiB です。バックエンドやプロキシの制約に合わせる必要がある場合は、`A13N_OTLP_TRACES_MAX_REQUEST_BYTES` により小さいバイト数を設定します。標準の `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` と `OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` は、それぞれトレースの圧縮方式とリクエスト単位のタイムアウトを上書きします。設定がなければ、対応する共通の `OTEL_EXPORTER_OTLP_*` 変数が使われます。

## 環境の監視

`monitoring.enabled` の既定値は `true` です。プル型のコレクターは `monitoring.collectors.vmagent` または `.alloy` で設定します（[コレクターの初期設定](environment-collectors.md#bootstrap-an-optional-collector)を参照）。必要に応じて、選択したワークスペースにプリセットを公開できます。

```toml
[monitoring.deployment_preset]
name = "Deployment metrics"
collector = "vmagent"
query_endpoint = "https://metrics.example.com"
workspace_ids = ["ws_example"]
```

## Kubernetes 環境

Kubernetes のサンドボックス Pod は、Helm で有効にするか、`control` と `worker` の両方に同じクラスタープロファイルを定義します。Helm では `kubernetesEnvironments.enabled: true`、`namespace: agent-sandboxes` を指定し、信頼できるプライベートネットワークでは `allowPlaintextEnvd: true` を設定します。

```toml title="service.toml"
[environments.kubernetes_clusters.in-cluster]
authentication = "in_cluster"
namespaces = ["agent-sandboxes"]
ownership_id = "production-service"
sandbox_service_account = "agent-sandbox"
allow_plaintext_envd = true
```

Kubernetes の外からローカルの `kind` クラスターを使う場合は、`authentication = "kubeconfig"` とともに `kubeconfig`、`context`、`allow_port_forward = true` を指定します（`kubectl` が必要です）。その後、[Kubernetes サンドボックス](environments.md#kubernetes-sandboxes)の手順に沿って、ワークスペースのプロバイダーとテンプレートを作成します。

## Kubernetes ブラウザー

Helm でマネージド Chromium Pod を有効にします（NetworkPolicy と PVC に対応する Kubernetes 1.32 以降で `kubernetesBrowsers.enabled: true`、`namespace: agent-browsers` を指定します）。続いて Console でプロバイダーを設定します（[ブラウザーガイド](browsers.md#kubernetes)を参照）。

## 関連ガイド

- [ワークスペースのプロビジョニングを設定する](workspace-provisioning.md)
- [Docker Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose) と [Helm チャート](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes)を使ったデプロイ
