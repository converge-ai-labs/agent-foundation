---
title: 組み込みプロバイダーの実行例
sidebarTitle: 組み込みプロバイダーの例
description: Direct Local、Local Envd の OS サンドボックス、Docker コンテナで、ターゲットの管理とファイル・シェル操作を試せる Python スクリプトです。
---

[`examples/environment-provider`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider) を実行すると、どのコンポーネントがターゲットを作成し、実行を開き、クローズ後に何が残るかを確認できます。まずは Direct Local でファイルの読み書きをオフラインで試してください。ほかの例では、ローカルデーモン、管理対象の Docker コンテナ、リモート接続を使います。実行には Harness、Docker の管理には Service を使います。エージェントやモデルの認証情報は不要です。クラウドのバックエンドについては、[クラウドプロバイダー](cloud-providers.md#cloud-providers)を参照してください。

## インストール

リポジトリをチェックアウトし、Python 3.13 以降と `uv` が使える状態で、独立したサンプルプロジェクトをインストールします。

```bash
cd examples/environment-provider
uv sync --locked
```

特に指定がない限り、以下のコマンドはこのディレクトリで実行します。このプロジェクトでは、実行用の `a13n-harness` と、Docker コンテナの作成・破棄用の `a13n-service` をインストールします。アプリケーション全体をコピーする場合は両方を残してください。実行だけであれば Harness で足ります。

## Direct Local

サンプルが使うワークスペースのディレクトリを指定します。ディレクトリがなければ作成し、そこに `provider-example.txt` を書き込みます。同名のファイルがあれば上書きします。

```bash
uv run environment-provider-example direct_local --workspace /absolute/path/to/workspace
```

出力に `read: hello from direct_local`、`state: none`、`workspace preserved: True` が含まれることを確認します。コマンド終了後は、ワークスペースの `provider-example.txt` を確認してください。

プログラムはコネクターを作成して一つの実行を開き、`/provider-example.txt` を読み書きしてから実行を閉じます。ファイルとディレクトリはホストが引き続き所有します。Direct Local はホストのアカウントで動作し、OS レベルの分離はありません。

## Local Envd

[Envd の運用](../a13n-envd/index.md)に従ってネイティブの実行ファイルをインストールまたはビルドし、その絶対パスを渡します。

```bash
uv run environment-provider-example local_envd --executable /absolute/path/to/a13n-envd
```

`read: hello from local_envd` が出力され、ワークスペースが残ることを確認します。ディレクトリを指定するには `--workspace /absolute/path/to/workspace` を追加します。既定値はカレントディレクトリ配下の `.environment-provider-example/local-envd-workspace` です。`--executable` を省略すると、`A13N_ENVD_EXECUTABLE`、`PATH` の順で実行ファイルを探します。

このアプリケーションには二つのライフサイクルがあります。`LocalEnvdProviderRuntime` がローカルデバイスを所有し、コネクターを開くたびに、作業ディレクトリが固定された独立したセッションが作られます。実行を閉じるとセッションが解放されます。その後、サンプルはホストランタイムを閉じますが、ワークスペースは残ります。

## Docker

自分のアカウントからアクセスできる Docker デーモンを起動します。リポジトリのルートでサンプルの既定イメージをビルドし、Docker のサンプルを実行します。

```bash
make image-sandbox
cd examples/environment-provider
uv run environment-provider-example docker
```

イメージは `a13n-sandbox:local` です。別の互換イメージを選ぶには `--image IMAGE` を使います。`first read` と `re-entry read` の値が一致し、その後に `target destroyed: True` が表示されます。

サンプルは次の順序で動作します。

1. 管理プロバイダーでコンテナを作成し、返された状態を保持します。
2. その状態からコネクターを作成します。一つの実行でファイルを書き込み、別の実行で読み取ります。
3. コンテナを残したまま、それぞれの実行を閉じます。
4. 管理プロバイダーの `destroy()` を明示的に呼び出し、ターゲットを削除します。

本番のホストでは、実行を開く前に管理状態を公開します。割り当てが失敗したり取り消されたりしたときは、`observed_environment_state(error, fallback)` で観測された参照を取得し、公開してください。実行は管理状態を書き戻さず、停止済みターゲットの再開や、見つからないターゲットの置き換えも行いません。ホスト側の状態公開手順は[ライフサイクル](lifecycle.md)を参照してください。

## Harness と組み合わせる

ホストでコネクターを準備し、Harness の実行オブジェクトを構築したら、[Harness の環境ガイド](../a13n-harness/environments.md#supply-a-source)にある `PreparedSource` の実装でコネクターをラップします。次のコードは、それらのオブジェクトがすでに存在する前提です。

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

Harness は実際に使われたマウントごとに新しい実行を開き、使い終わると閉じます。モデルから環境ツールを使えるようにするには `DynamicEnvironmentCapability` を追加します。エージェントをオフラインで動かす一連の手順は、[エージェントアプリケーションのサンプル](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app)を参照してください。

## HTTP と WebSocket で Envd に接続する

ネイティブの実行ファイルを用意し、サンプルのディレクトリでいずれかの通信方式を試します。実行ファイルの場所が異なる場合はパスを書き換えてください。

```bash
uv run environment-provider-example remote_envd_demo \
  --transport http --executable ../../target/debug/a13n-envd
uv run environment-provider-example remote_envd_demo \
  --transport websocket --executable ../../target/debug/a13n-envd
```

各サンプルは一時デーモンを起動し、一つのコネクター上の別々のセッションでファイルを書き込み、読み取ります。結果として `independent Sessions: True` が表示されます。実行を閉じてもデーモンは残り、その後でサンプル側の運用コードがデーモンを停止して一時ワークスペースを削除します。

既存デーモンへの接続や、ホスト側の WebSocket ハンドラーの実装については、[リモート Envd](remote-envd.md)を参照してください。

## 動作を確認する

オフラインでの簡易確認には、上記の Direct Local コマンドを使います。Envd と Docker の例には、それぞれのランタイムが必要です。独立したサンプルプロジェクトを変更した場合は、リポジトリのルートで `make examples-check-all` を実行して、Lint、型チェック、テスト、ビルドを確認します。
