---
title: デーモンの設定とトランスポート
sidebarTitle: 設定とトランスポート
description: Envd の標準入出力、HTTP、リバース WebSocket の接続方式と、Session の既定値、コマンド実行、システムテレメトリ収集を設定します。
---

`a13n-envd` の起動時に、ホストへの接続方式、許可するコマンド、実行に使う OS アカウントを設定します。サンドボックスの設定が組み込まれたコンテナは[サンドボックスイメージ](sandbox.md)を参照してください。

## Service に接続する

`write` 権限を持つ API トークンを用意し、権限が `0600` のファイルに保存します。このトークンを使って Service のワークスペースにコンピューターを登録します。

```sh
a13n-envd connect-service https://control.example.com --host work \
  --workspace-id ws_example --api-token-file /private/path/api-token \
  --default-working-directory /path/to/project
```

初回起動時にコンピューターが登録され、デバイス専用の認証情報が `--state-dir`（既定値は `~/.a13n-envd`）に保存されます。次回以降の起動では API トークンファイルを指定せずに `a13n-envd connect-service work` を実行します。

保存した認証情報を紛失した場合は、`If-Match` を付けて `POST /api/v1/client-environments/{id}/rotate-credential?workspace_id=…` を呼び出し、認証情報をローテーションします。新しいトークンを非公開ファイルに保存し、`--credential-file /private/path/device-token` を指定して再起動します。

## Harness UI に接続する

Harness UI サーバーへのアウトバウンド接続を開始します。

```console
a13n-envd connect https://host.example.com --host work
```

1. 表示された承認用 URL を開いてサインインし、確認コードが一致する接続を承認します。
2. Envd は起動したままにします。次回以降の起動では `a13n-envd connect work` を実行します。

ループバック（`http://127.0.0.1:8765`）以外の接続には HTTPS が必要です。プライベート CA は `--ca-file`、表示名は `--name`、既定のパスは `--default-working-directory` で指定します。

### 保存したインスタンスと接続先ホスト

Envd はデバイスの識別情報とホストごとの認証情報を `--state-dir`（`A13N_ENVD_STATE_DIR`、Unix では既定で `~/.a13n-envd`、Windows では `%LOCALAPPDATA%/.a13n-envd`）に保存します。

1 台のコンピューターから異なる 2 台のホストに接続するには、それぞれ固有の `--instance` と `--host` を指定し、別のプロセスで起動します。

```console
a13n-envd connect https://personal.example.com --instance personal --host personal
a13n-envd connect https://team.example.com --instance team --host team
```

再起動後も状態ディレクトリを維持し、アカウントの認証情報と同等に保護してください。

## コマンドを有効にする

Envd が既定で許可するのはファイル操作です。実行用のアカウントで `/bin/sh`（Unix）または PowerShell（Windows）を使う場合は Full Control を有効にします。

```bash
A13N_ENVD_FULL_CONTROL=1 a13n-envd connect https://host.example.com
```

コマンドを明示的に許可するには、`full_control` を省略し、デーモンの設定 JSON に `trusted_executable_roots` と `shell_profiles` を記述します。

```json
{
  "default_working_directory": "/absolute/path/to/workspace",
  "trusted_executable_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
  "shell_profiles": [
    {
      "profile_id": "sh",
      "display_name": "POSIX shell",
      "native_executable": "/bin/sh",
      "fixed_arguments": ["-c"],
      "executable_search_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
      "max_script_bytes": 1048576
    }
  ]
}
```

## 設定の優先順位

<span id="minimal-standalone-configuration"></span>

Envd は次の 5 層を優先度が低い順にマージします。オブジェクトは再帰的にマージし、スカラー値と配列は上位の値で置き換えます。

1. 組み込みの既定値
2. `--config /path/to/a13n-envd.json`
3. `A13N_ENVD_CONFIG_JSON`
4. スカラー値の環境変数 `A13N_ENVD_*`（例：`A13N_ENVD_FULL_CONTROL=true`、`A13N_ENVD_DEVICE_ID=...`、`A13N_ENVD_ALLOW_SUDO=false`）
5. 明示的に指定した CLI フラグ

## 接続方式のプロファイル

デプロイ方法に合わせて `A13N_ENVD_TRANSPORT` を設定します。

| プロファイル        | 接続の方向                     | 主な用途                                                          |
| ------------------- | ------------------------------ | ----------------------------------------------------------------- |
| `stdio`             | 親プロセスのパイプ             | ホストが管理するローカルデーモン（既定）                          |
| `http`              | ホストから Envd に接続         | 直接 HTTPS で接続するデーモン、またはループバックの HTTP デーモン |
| `reverse_websocket` | Envd からホストに接続（`wss`） | NAT やファイアウォールの内部からのアウトバウンド接続              |

ループバックの HTTP で起動する例です。

```bash
mkdir -p "$HOME/.a13n-envd-runtime" && chmod 700 "$HOME/.a13n-envd-runtime"
export A13N_ENVD_RUNTIME_DIR="$HOME/.a13n-envd-runtime"
export A13N_ENVD_DEVICE_ID=device-http-example
export A13N_ENVD_TRANSPORT=http
export A13N_ENVD_HTTP_BIND=127.0.0.1:8787
export A13N_ENVD_HTTP_CREDENTIAL_FILE=/private/envd-token
export A13N_ENVD_HTTP_PLAINTEXT_SCOPE=loopback
a13n-envd --default-working-directory /absolute/path/to/workspace
```

HTTPS の場合は `A13N_ENVD_HTTP_PLAINTEXT_SCOPE` を解除し、`A13N_ENVD_HTTP_TLS_CERT_FILE` と `A13N_ENVD_HTTP_TLS_KEY_FILE` を設定します。`reverse_websocket` の場合は `A13N_ENVD_REVERSE_WS_URL` と `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE` を指定します。

## デーモンのライフサイクルと再起動

<span id="lifecycle-and-ownership"></span>

| デプロイ方法                                             | コマンド                        | 再起動の担当                                  |
| -------------------------------------------------------- | ------------------------------- | --------------------------------------------- |
| 外部サービスマネージャー、またはホストが管理する `stdio` | `a13n-envd daemon [options]`    | サービスマネージャーまたはホスト              |
| スタンドアロンの HTTP またはリバース WebSocket           | `a13n-envd supervise [options]` | 組み込みのスーパーバイザー（最大 3 回再起動） |

再起動後もデバイス ID、ワークスペースのファイル、認証情報は引き継がれます。世代は新しくなるため、クライアントは新しい Session を開きます。

### リモート作業中の自動スリープ

`connect` と `connect-service` の既定値は `--keep-awake active` です。Envd は、すべての作業が終わり、かつ最後の作業リクエストから 5 分が経過するまで、自動スリープを抑止するよう OS に要求します。アイドル状態の接続やキープアライブでは延長されません。長時間のジョブや接続中の画面ストリームは、画面に変化がなくてもバッテリーを消費します。

通常のスリープ設定を使うには `a13n-envd connect work --keep-awake off` を実行します。単独起動のデーモンの既定値は `off` です。`--keep-awake active` で有効にできます。環境変数 `A13N_ENVD_KEEP_AWAKE` または JSON フィールド `keep_awake` でも設定できます。

画面の消灯やロックは通常どおりです。ロック中はデスクトップ操作が制限されることがあります。手動操作、ふたを閉じる操作、バッテリー残量の低下、OS のポリシーによってスリープする場合があります。Linux では GNOME、KDE、systemd-logind のいずれかの対応が必要です。Linux の管理ブローカーでは OS が電源を管理します。

## ネイティブ実行ユーザーと sudo

Linux 上の Envd は既定で起動元のユーザーとして動作します。root で起動し、事前に用意した非 root アカウントに切り替えるには、`execution.uid` と `execution.gid`（または `A13N_ENVD_EXECUTION_UID` と `A13N_ENVD_EXECUTION_GID`）を両方指定します。

> [!IMPORTANT]
> `execution.allow_sudo` の既定値は `true` です（動作はイメージの sudoers に従います）。Linux で `no_new_privs` により権限昇格をブロックするには、`--allow-sudo false` を渡すか `A13N_ENVD_ALLOW_SUDO=false` を設定します。

## ヘルスチェックと監視

### オプションのヘルスチェック

認証なしの HTTP 生存確認を有効にできます（`GET /healthz` または `/ping` が `200 ok` を返します）。

```bash
A13N_ENVD_HEALTH_ENABLED=true A13N_ENVD_HEALTH_BIND=127.0.0.1:8080 a13n-envd daemon
```

### システム情報とリソースの監視

Envd はホストまたはコンテナの CPU、メモリ、ディスクのメトリクスをサンプリングし、Prometheus または OpenTelemetry 経由でエクスポートできます。設定は[監視とメトリクス](monitoring.md)を参照してください。

## スタンドアロン設定のフィールドリファレンス

| JSON フィールド                              | 既定値 / 用途                                                                                          |
| -------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `device_id`                                  | 固定のデバイス識別子。既定値はインストールの状態ディレクトリに基づきます。                             |
| `default_working_directory`                  | Session 開始時の作業ディレクトリ。既定値はデーモンの起動時の作業ディレクトリです。                     |
| `directory_discovery`                        | `true`。Session を開く前に、制限付きでディレクトリを参照できます。                                     |
| `keep_awake`                                 | `off` / `active`                                                                                       |
| `idle_timeout_ms` / `max_lifetime_ms`        | Session の既定のアイドルタイムアウト（`3600000` ms）と最大有効期間です。                               |
| `vm_startup_timeout_ms`                      | `120000` ms。VM の起動を受け入れるまでの時間上限です。                                                 |
| `execution.uid`、`execution.gid`             | Linux の UID と GID を対で指定するオプションです。                                                     |
| `execution.allow_sudo`                       | `true`。Linux で `no_new_privs` を適用するには `false` を指定します。                                  |
| `sandbox`                                    | `{"mode":"disabled"}`、Linux の `filesystem`、またはディレクトリの `grants` を伴う `restricted` です。 |
| `egress`                                     | `{"mode":"inherit"}`、`deny`、または `controlled` です（[Session のエグレス](egress.md)を参照）。      |
| `full_control`                               | `false`。有効にするとネイティブシェルが使え、環境変数を継承します。                                    |
| `computer_use`                               | `false`。デスクトップ操作を明示的に有効にします（[Computer Use](computer-use.md)を参照）。             |
| `trusted_executable_roots`、`shell_profiles` | `full_control` が `false` のときにコマンドの許可リストを明示します。                                   |
| `limits`                                     | デバイスおよび Session ごとの並行実行数、ファイルサイズ、スプールの上限です。                          |
