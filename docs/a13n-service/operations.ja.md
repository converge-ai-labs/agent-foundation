---
title: Service を運用する
description: コントロールとワーカーのロールをスケールし、稼働準備を確認します。リリースごとのアップグレード手順、状態のバックアップ、Outboxの配信設定も説明します。
---

デプロイ先の共有ストレージと暗号化キーを使うよう、`a13n-service` の各サブコマンドの**前に** `--config service.toml` を指定します。

## プロセスのロール

| ロール        | 役割                                                                                                       |
| ------------- | ---------------------------------------------------------------------------------------------------------- |
| `all`（既定） | API、Console、バックグラウンドの定期処理、自動マイグレーション、エージェントの実行                         |
| `control`     | API、Console、SSE ストリーム、バックグラウンドの定期処理                                                   |
| `worker`      | エージェントの実行試行を取得し、Harness で処理します（HTTP では `/healthz` と `/readyz` のプローブのみ）。 |

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

各レプリカの `/healthz`（`200 ok`）と `/readyz`（`200 ready`）を確認します。`"degraded": ["redis"]` は、Redis に接続できない一方、永続データの PostgreSQL からの読み取りは引き続き可能であることを示します。プロセス管理システムの終了猶予時間には、`worker.drain_seconds` + `tool_executions.shutdown_grace_seconds` + `finalization_seconds` の合計を確保してください。

## バックアップ

アップグレード前に、同じ整合性のある復旧時点から、次の 3 つをまとめてバックアップします（[アップグレード時の注意事項](upgrade-notes.md)を参照）。

1. **PostgreSQL:** アカウント、リソース、実行記録、オブジェクトへのポインター。
2. **オブジェクトストレージ:** チェックポイント、会話記録、アセット、スキルのバンドル。
3. **暗号化キー（`encryption.key_file` またはキーリング）:** 保存したプロバイダーや接続のシークレットを復号するために必要です。

## スキーマのマイグレーション

`all` と `control` は起動時に自動でマイグレーションを行います（`database.auto_migrate = true`、PostgreSQL のアドバイザリロックで排他制御します）。`worker` はマイグレーションを行いません。専用のマイグレーション Job を使う場合は、サービスを提供するレプリカで `database.auto_migrate = false` を設定し、次を実行します。

```sh
a13n-service --config service.toml migrate
a13n-service --config service.toml migrate --check
```

### ロールを分けた構成で Realtime を展開する

1. 更新先のイメージで `a13n-service --config service.toml migrate` を実行し、マイグレーション Job が成功するまで待ちます。
2. すべての `worker` レプリカを更新先イメージに切り替えます。準備完了を確認し、古いワーカーが実行を取得しなくなったことを確認してから次に進みます。
3. `control` レプリカを切り替えます。テスト通話を開始し、`ready` に達して正常に終了することを確認します。

この順序にすると、古いワーカーでは処理できない Realtime 実行を新しいコントロールレプリカが受け付ける事態を防げます。ワーカーが停止に向けた処理に入ると、通話が終了することがあります。クライアントは、直前の実行が確定した後に同じスレッドへ再接続できます。[Realtime の処理容量とメトリクス](monitoring.md#realtime-capacity-and-health)を参照してください。

## Outboxの保持期間と処理容量

Webhook とメールの配信、および非同期のクリーンアップは、永続化された Outbox を介して少なくとも 1 回実行されます。種類ごとの保持期間とワーカーの並列度を `service.toml` で調整します。

```toml
[outbox.by_kind.webhook]
delivered_retention_seconds = 604800

[outbox.by_kind.checkpoint_cleanup]
delivered_retention_seconds = 3600
parallel = 2
```

すべての `all` / `control` レプリカを対象に、`a13n_outbox_backlog_alert == 1` と `a13n_outbox_dead == 1` をアラート条件に設定します。vmagent/Alloy でプル型の監視を行う場合は、コレクターごとに `writer = true` のレプリカを厳密に 1 つだけ稼働させます（[コレクターの初期設定](environment-collectors.md#bootstrap-an-optional-collector)を参照）。

## 運用担当者向け CLI リファレンス

| コマンド（`a13n-service --config service.toml ...`）          | 用途                                                                                                                                                     |
| ------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `bootstrap --email EMAIL [--password-stdin]`                  | 最初の組織、ワークスペース、管理者を初期化します（[はじめに](get-started.md)を参照）。                                                                   |
| `user disable --email EMAIL` / `user enable --email EMAIL`    | ユーザーアカウントを停止または復旧します（[運用担当者によるアカウント管理](identity.md#operator-account-control)を参照）。                               |
| `user reset-password --email EMAIL [--password-stdin]`        | ローカルパスワードで認証する有効なユーザーのパスワードをリセットします（[運用担当者によるアカウント管理](identity.md#operator-account-control)を参照）。 |
| `migrate [--check]`                                           | データベーススキーマを更新または検証します。                                                                                                             |
| `migrate-run-objects [--apply --backup-dir PATH] [--limit N]` | 全レプリカを停止した状態で、旧形式の実行オブジェクトを変換します。                                                                                       |
| `run [--role all\|control\|worker]`                           | Service プロセスを起動します。                                                                                                                           |

<span id="convert-legacy-run-objects"></span>
