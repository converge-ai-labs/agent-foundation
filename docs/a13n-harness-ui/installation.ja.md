---
title: インストールとアップグレード
description: uv tool install でターミナル TUI とブラウザー WebUI をインストールし、動作確認とアップグレードを行います。
---

通常は公開パッケージをインストールしてください。ターミナルインターフェースとビルド済みの WebUI アセットが一つのパッケージに含まれます。事前に [uv](https://docs.astral.sh/uv/getting-started/installation/) をインストールしてください。

## Harness UI をインストールする

1. Harness UI 専用のツール環境にインストールします。

   ```console
   uv tool install a13n-harness-ui
   ```

2. シェルでコマンドが見つかることを確認します。

   ```console
   a13n-harness-ui --help
   ```

   コマンドの使い方とサブコマンドが表示されます。コマンドが見つからない場合は、`uv tool update-shell` を実行し、シェルを起動し直して再度試してください。

3. Agent に作業させたいディレクトリを開いて起動します。

   ```console
   cd your-repository
   a13n-harness-ui
   ```

   `your-repository` は作業先のディレクトリに置き換えてください。初回は[最初の Agent のセットアップ](setup.md)に進みます。ガイドの最後でテストメッセージを送り、ファイルやシェルのツールと切り分けてモデルへの接続を確認できます。

## WebUI

同じインストールをブラウザーから使うには、次を実行します。

```console
a13n-harness-ui webui
```

表示されたログインリンクを開き、フォアグラウンドのサーバーは起動したままにしてください。WebUI にもセットアップウィザードがあります。ホストのファイルとターミナルの共有はデフォルトで有効です。無効にするには `a13n-harness-ui webui --no-share-computer` で起動します。他の人にアクセスを共有する前に [WebUI](webui.md) を参照してください。

### Browser Use の前提条件

オプションのホストブラウザーは、WebUI を表示しているクライアントとは別に、Linux または macOS の WebUI ホスト上で動きます。対応するブラウザーと、OS に応じた画面表示やデスクトップの権限が必要です。前提条件、インストール、初回のページ表示は[ホストブラウザーのセットアップ](host-browser.md#first-time-setup)を参照してください。`--no-share-computer` を指定すると、ホストのファイルとターミナルに加え、ホストブラウザーも共有されません。

## アップグレードする

同じデータルートを使うすべてのインストールをまとめて更新します。

1. 対象の TUI と WebUI のプロセスを停止します。

2. uv のツールとしてインストールした場合は次を実行します。

   ```console
   a13n-harness-ui update
   ```

   `PATH` に `uv` が必要です。コマンドは追加確認なしで更新を進めます。Windows では実行ファイルを置き換えられるよう、更新用ウィンドウを開いてコマンドが終了します。ウィンドウに成功と表示されたら Enter を押して閉じます。macOS と Linux ではコマンドの終了を待ってください。

   Linux で uv のツールディレクトリが ZFS 上にある場合は、ファイルのクローンに失敗しないよう、デフォルトで `UV_LINK_MODE=copy` が使われます。変更する場合は `UV_LINK_MODE` を設定してください。

   インストーラーの終了ステータスが必要なスクリプトでは、`uv tool upgrade a13n-harness-ui` を直接実行してください。ZFS での直接更新は[アップグレードのトラブルシューティング](automation-and-troubleshooting.md#update-harness-ui-and-the-envd-runtime)を参照してください。Windows で終了ステータスが 0 の場合は、更新用プロセスへの引き継ぎが完了したことを示します。別の方法でインストールした場合は、元のパッケージマネージャーで更新してください。

3. 共有しているすべてのインストールを更新した後、アプリを再起動し、開いている WebUI のページを再読み込みします。

新バージョンを起動する前に、同じデータルートを使うインストールをすべて更新してください。現行のチェックポイントはペイロードコーデック `2` を使います。コーデック `1` のみに対応した旧バージョンでは、新しく書き込まれたチェックポイントを読めません。チェックポイント形式が大きく変わるバージョンへの更新、異なるバージョンの併用、ダウングレードの前にはリリースノートを確認してください。非互換の形式へ移行する前に、バックアップを残しておきます。

Harness UI は新しいリリースがあるとターミナルと WebUI の **Settings → Diagnostics → About** に表示します。一度だけ確認を省略するには `--no-update-check` を指定します。以降の起動でも省略するには、ルート YAML に `process.update_check: false` を設定してください。[更新とログ](automation-and-troubleshooting.md#logs-updates-and-exit)も参照してください。

### 依存関係の互換性

パッケージマネージャーで Harness UI を更新し、互換性のある依存パッケージ（Harness、Stream Protocol、Envd Client、ロギング）をまとめて解決します。解決に失敗した場合は、環境で個別に固定しているバージョンを見直してください。

### Sandbox ランタイム

Full Control では Envd のダウンロードは不要です。Sandbox はアップグレード後も含め、必要になった時点でインストール済みの `a13n-envd-client` に対応するバージョンのデーモンを取得します。バージョンが `0.0.0` のソースビルドでは、動作を確認済みの `a13n-envd` 実行ファイルを明示的に指定してください。[Envd のインストール](../a13n-envd/installation.md)を参照してください。

## ソースから実行する

Harness UI の開発や、`main` のドキュメントに沿った動作確認には、この方法を使います。[CONTRIBUTING.md](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md) に従って開発に必要なツールを用意し、次を実行します。

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
make a13n-harness-ui
```

この Make ターゲットは、ロックファイルに従って依存関係を同期し、[組み込みの設定スキル](skills-and-content-plugins.md#built-in-configuration-skill)を再ビルドして、起動時の更新確認を省略します。ブランチを切り替えたら再実行してください。ドキュメントを編集した後、スキルだけをビルドし直すには `make a13n-harness-ui-skills` を実行します。

このドキュメントのソースは `main` に追従しています。公開済みのリリースと内容が異なる場合は、そのリリースのドキュメントとメタデータで対応する設定を確認してください。

## 次のステップ

[最初の Agent をセットアップ](setup.md)してモデルのアカウントを接続し、応答を確認してください。
