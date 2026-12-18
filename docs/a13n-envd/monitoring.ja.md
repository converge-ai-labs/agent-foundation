---
title: デバイスの監視とメトリクス
sidebarTitle: 監視
description: Envd デバイスからホストやコンテナの CPU、メモリ、ディスク、ネットワークのテレメトリを収集し、Prometheus や OTLP でメトリクスをエクスポートします。
---

Envd の各デプロイ先で、ホスト、コンテナ、ファイルシステム、デーモンの稼働状態を監視できます。デーモンの起動やリスナーの設定は[デーモンの設定](configuration.md)を参照してください。

## システム情報とリソースの監視

OS、カーネル、アーキテクチャ、CPU の静的な情報は EIP の `initialize` または `device.describe` で取得します。`connect` モード、または OTLP エクスポートが設定されている場合は、リソースを 10 秒ごとに自動でサンプリングします。他の起動モードではデーモンの設定 JSON に `"monitoring"` を指定します（`"monitoring": null` でサンプリングを無効化します）。

```json
{
  "monitoring": {
    "sample_interval_ms": 10000,
    "filesystems": {"workspace": "/workspace"}
  }
}
```

`sample_interval_ms` の範囲は `1000`～`60000` ms です。`filesystems` には名前を付けたネイティブの絶対パスを 16 件まで指定できます。`monitoring: {}` では既定値に加えてローカルファイルシステムの自動検出が適用されます。Linux コンテナでは `"cgroup_v2_directory": "/sys/fs/cgroup/your-group"` を追加すると、コンテナ単位の CPU、メモリ、I/O、PSI メトリクスを取得できます。

キャッシュ済みのサンプルは、初期化済みの Python の `device` 接続を通じて取得できます。Session を開く必要はありません。

```python
info = (await device.describe()).system_info
report = await device.metrics()
if report.sample is not None:
    sample = report.sample
    print(sample.system.cpu_busy_percent, sample.system.memory_available_bytes)
    print(sample.sample_age_ms, sample.sequence)
```

| サンプルのグループ                        | 主な観測データ                                                                                                                                                 |
| ----------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `sample.system`                           | `cpu_busy_percent`（0～100）、`logical_cpu_count`、`memory_total_bytes`、`memory_available_bytes`、`cpu_time_seconds`、スワップとコミット、Linux の `pressure` |
| `sample.cgroup_v2`                        | Linux の cgroup v2 を使用する場合の CPU 使用量とスロットリング、メモリ使用量・イベント・上限、タスク数、デバイス I/O、PSI                                      |
| `sample.filesystems`、`local_filesystems` | 指定した対象と自動検出した最大 16 個のローカルマウントについて、総容量、空き容量、利用可能容量（バイト）、取得できる場合は inode 数                            |
| `sample.network`、`disks`、`connections`  | 最大 64 個の NIC、64 個のブロックデバイスの累積カウンター、および TCP の状態別集計と UDP のソケット数                                                          |
| `sample.daemon`                           | アクティブな Envd の Session、コマンドグループ、ファイル転送、トランスポート接続、保持した出力のバイト数                                                       |

時系列の重複は `(device_id, generation, sample.sequence)` で除去します。`generation` が変わったときや累積カウンターが減ったときは、変化率の基準をリセットします。

## Prometheus または OpenTelemetry でエクスポートする

時系列の重複を避けるため、デバイスごとに取り込み経路を **1 つ**選びます。

### ネイティブの OTLP プッシュ（アウトバウンドの `connect` を含むすべての接続方式）

```bash
export OTEL_METRICS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_ENDPOINT=https://collector.example.com:4318
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_METRIC_EXPORT_INTERVAL=10000
a13n-envd connect https://host.example.com
```

| 環境変数                                                                       | 動作                                                                                        |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` / `_METRICS_ENDPOINT`                            | ベース URL（`/v1/metrics` を付加）またはメトリクスの正確な URL                              |
| `OTEL_EXPORTER_OTLP[_METRICS]_PROTOCOL`                                        | `http/protobuf`（既定）または `grpc`（通常はポート `4317`）                                 |
| `OTEL_EXPORTER_OTLP[_METRICS]_HEADERS` / `_TIMEOUT`                            | パーセントエンコード済みの `key=value` 形式のヘッダーとエクスポートのタイムアウト（ms）     |
| `OTEL_EXPORTER_OTLP[_METRICS]_CERTIFICATE`、`CLIENT_*`                         | カスタムの PEM 形式のルート CA と、必要に応じて mTLS クライアントの証明書と鍵               |
| `OTEL_METRIC_EXPORT_INTERVAL`、`OTEL_SERVICE_NAME`、`OTEL_RESOURCE_ATTRIBUTES` | プッシュ間隔（ms、既定値は `60000`）とリソースのタグ（`service.instance.id` = デバイス ID） |

### Prometheus の HTTP スクレイプ（HTTP リスナーの `GET /metrics`）

Prometheus または OpenTelemetry Collector のホストには、リスナーの Bearer トークンをアクセス制限付きのシークレットファイルとしてマウントします。このトークンは `/metrics` に加えて EIP へのアクセスも許可します。

```yaml
scrape_configs:
  - job_name: envd
    scrape_interval: 10s
    scrape_timeout: 5s
    scheme: https
    metrics_path: /metrics
    authorization:
      type: Bearer
      credentials_file: /run/secrets/envd-token
    tls_config:
      ca_file: /etc/prometheus/envd-ca.pem
    static_configs:
      - targets: [envd.example.com:8443]
```

### 主なメトリクス系列とサンプルの鮮度

| 系列                                                                             | 意味                                                                                                        |
| -------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| `envd_sample_available`、`envd_sample_fresh`、`envd_sample_age_seconds`          | サンプルキャッシュの状態。経過時間が `2 * sample_interval` を超えると `envd_sample_fresh == 0` になります。 |
| `envd_system_cpu_busy_ratio`、`envd_system_cpu_time_seconds_total`               | ホスト CPU の稼働率（`0`～`1`）とモード別の累積秒数                                                         |
| `envd_system_memory_total_bytes`、`envd_system_memory_available_bytes`           | ホストの物理メモリ容量と利用可能メモリ                                                                      |
| `envd_cgroup_cpu_usage_seconds_total`、`envd_cgroup_cpu_throttled_seconds_total` | コンテナの cgroup v2 における CPU 使用時間とスロットリング時間（秒）                                        |
| `envd_cgroup_memory_current_bytes`、`envd_cgroup_memory_events_total`            | コンテナの cgroup v2 におけるメモリ使用量と OOM・上限イベント                                               |
| `envd_system_pressure_ratio`、`envd_cgroup_pressure_ratio`                       | `10` / `60` / `300` 秒のウィンドウで計測した Linux の PSI 比率                                              |
| `envd_filesystem_available`、`envd_filesystem_available_bytes`                   | 指定したファイルシステムが読み取り可能か、およびアカウントが利用できるバイト数                              |

`up{job="envd"} == 0` と `envd_sample_fresh{job="envd"} == 0` の両方をアラート条件に設定します。監視が無効な場合は `/metrics` が `404`、認証情報が無効な場合は `401` を返します。
