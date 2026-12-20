---
title: Envd をインストールする
sidebarTitle: インストール
description: 検証済みの a13n-envd リリースバイナリを入手し、標準、スリム、デスクトップ、VM の構成を選択する方法と、Cargo でソースからビルドする手順です。
---

ファイル操作、コマンド実行、デスクトップ操作を行うマシンに `a13n-envd` をインストールします。Harness UI のローカル Sandbox モードでは対応するバイナリが自動でダウンロードされます。マシンをリモートデバイスとして登録する場合や `a13n-envd` を直接管理する場合は、このガイドに従ってください。

## バイナリの種類を選ぶ

Linux、macOS、Windows 向けの 6 つのリリースターゲットでは、すべて `slim` と `default` を公開しています。Linux には `vm` もあります。どの種類も同じ EIP スキーマを使います。インストール済みのバイナリの種類は `a13n-envd --build-variant` で確認できます。

| 種類          | 含まれる機能                                                                                                                   | アーカイブのサフィックス |
| ------------- | ------------------------------------------------------------------------------------------------------------------------------ | ------------------------ |
| `slim`        | ファイル操作、シェルとプロセス、転送、ネイティブ分離とエグレス、トランスポートと TLS、監視とエクスポート、登録、アップデーター | `-slim`                  |
| `default`     | `slim` の機能に加え、ネイティブデスクトップのスクリーンショット、入力、クリップボード、アクセシビリティ                        | なし                     |
| `vm`（Linux） | `default` の機能に加え、組み込みの microVM バックエンド                                                                        | `-vm`                    |

インストーラーの既定値は `default` です。ヘッドレスサーバーには `--variant slim`（`A13N_ENVD_VARIANT=slim`）、Linux 上で microVM による分離を使う場合は `--variant vm`（`A13N_ENVD_VARIANT=vm`）を指定します。

## 同じバージョンのバイナリをビルドする

ソースから開発する場合は、バージョンをそろえるために `a13n-envd-client` と同じチェックアウトで `a13n-envd` をビルドします。

```bash
cargo build --locked --package a13n-envd
export A13N_ENVD_EXECUTABLE="$PWD/target/debug/a13n-envd"
```

`slim` のビルドには `--no-default-features` を使います。`vm` のビルドには Linux 上で `BOXLITE_DEPS_STUB=2 BOXLITE_EMBED_RUNTIME=1 cargo build --locked --package a13n-envd --features vm` を実行します。C コンパイラーと `protoc >= 3.12` が必要です。

## Console からこのコンピューターに接続する

Service のワークスペースにワークステーションを登録するには、**Console → Environments → Instances → Connect my computer** を開きます。

- **macOS のランチャーアプリ（ソースのチェックアウト）：** 上記のバイナリをビルドし、`make envd-app-install`（アップグレード時は `ENVD_APP_ARGS=--replace`）で `~/Applications/A13N Envd.app` をインストールします。**Connect my computer** をクリックしてアプリ内で作業ディレクトリとデスクトップへのアクセスの有無を選び、6 桁のペアリングコードを Console に入力します。デスクトップ操作を有効にする場合は、macOS の画面収録とアクセシビリティの権限を許可します。
- **ターミナルでのペアリング（Linux、Windows、またはランチャーを使わない macOS）：** Console で **Connect from a terminal** を選び、コピーした `a13n-envd connect-service --pairing-id ...` を 10 分以内に実行します。`A13N_ENVD_FULL_CONTROL=1` を指定するとシェルの制限が解除され、`--computer-use true` を使うとデスクトップ操作が有効になります。保存したプロファイルには、いつでも `a13n-envd connect-service <saved-host-name>` で再接続できます。

## 公開済みのバイナリをインストールする

ネイティブの `a13n-envd` とインストール済みの Python パッケージ [`a13n-envd-client`](python-client.md#install) のバージョンをそろえます（`1.2.3rc1` には `1.2.3-rc.1` が対応します）。どちらのインストーラーも `SHA256SUMS` を検証してからアトミックに展開します。

### Linux と macOS

```bash
curl -fsSLo install-a13n-envd.sh \
  https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.sh
ENVD_VERSION="$(python -c 'from importlib.metadata import version; import re; print(re.sub(r"rc([0-9]+)$", r"-rc.\1", version("a13n-envd-client")))')"
sh install-a13n-envd.sh --version "$ENVD_VERSION" --install-dir "$HOME/.local/bin"
"$HOME/.local/bin/a13n-envd" --version
```

### Windows（PowerShell）

```powershell
Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.ps1' -OutFile install-a13n-envd.ps1
$envdVersion = python -c "from importlib.metadata import version; import re; print(re.sub(r'rc([0-9]+)$', r'-rc.\1', version('a13n-envd-client')))"
& .\install-a13n-envd.ps1 --version $envdVersion --install-dir "$env:LOCALAPPDATA\A13N\bin"
& "$env:LOCALAPPDATA\A13N\bin\a13n-envd.exe" --version
```

| インストーラーのフラグ               | 環境変数                        | 動作                                                                                                       |
| ------------------------------------ | ------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `--version X.Y.Z`                    | `A13N_ENVD_VERSION`             | ネイティブバイナリのバージョンを明示します。省略すると公開済みの最新安定版を参照します。                   |
| `--install-dir PATH`                 | `A13N_ENVD_INSTALL_DIR`         | インストール先です（`~/.local/bin`、root では `/usr/local/bin`、Windows では `%LOCALAPPDATA%\A13N\bin`）。 |
| `--variant default\|slim\|vm`        | `A13N_ENVD_VARIANT`             | アーカイブの種類です。省略すると `default` です。                                                          |
| `--add-to-path` / `--no-add-to-path` | `A13N_ENVD_ADD_TO_PATH=1` / `0` | インストール先を現在のユーザーのシェルまたはプロファイルの `PATH` に追加するか指定します。                 |

## インストール済みのバイナリを更新する

実行中のワーカーに異なるバージョンが混在しないように、まず対象のバイナリを使っている `a13n-envd` デーモンを停止します。その後、組み込みのアップデーターを実行します。

```console
a13n-envd update --check
a13n-envd update
# Pin a specific client-matched version, reinstall, or switch flavors:
a13n-envd update --version 0.12.1
a13n-envd update --version 0.12.1 --variant slim
```

macOS で更新後に画面収録やアクセシビリティの許可を再度求められた場合は、[macOS の権限を復元する](computer-use.md#restore-macos-permissions-after-an-upgrade)を参照してください。コンテナを利用する場合は、[サンドボックスイメージ](sandbox.md)（`<version>`、`<version>-vm`、`<version>-slim-vm`、`<version>-desktop-vm`）、[デーモンの設定](configuration.md)、[実行境界](isolation.md)を参照してください。
