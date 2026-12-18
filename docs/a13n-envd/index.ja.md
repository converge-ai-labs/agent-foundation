---
title: Envd
sidebarTitle: 概要
description: Environment Interaction Protocol（EIP）を実装する Rust 製のネイティブ実行デーモンです。OS サンドボックス、アウトバウンド通信のフィルタリング、Computer Use、テレメトリに対応します。
---

Envd は、ローカルマシン、リモートマシン、サンドボックスでファイル操作とコマンド実行を担います。OS サンドボックスとエグレスのポリシーを適用し、共有デスクトップを操作したり、Device のメトリクスを収集したりすることもできます。クライアントは、標準入出力（stdio）、HTTP(S)、または外向きに接続するリバース WebSocket を介して、**Environment Interaction Protocol (EIP)** で通信します。

エージェントからは [Harness の Environment Provider](../environments/index.md) を介して接続します。アプリケーションから EIP を直接呼び出す場合は、[Python クライアント](python-client.md)を使います。Host が権限とデプロイ先の境界を決め、Envd が選択された実行ポリシーを適用します。Environment Provider はベンダー側のリソースを管理し、接続を準備します。

## 目的別ガイド

| やりたいこと                                                 | 参照先                                                                   |
| ------------------------------------------------------------ | ------------------------------------------------------------------------ |
| Harness UI を使う                                            | [Harness UI の実行権限](../a13n-harness-ui/environments-and-projects.md) |
| モデルなしでローカルの EIP 実行環境を試す                    | [Local Envd のサンプル](#try-local-envd)                                 |
| 対応するネイティブ実行ファイルをインストールする             | [インストール](installation.md)                                          |
| エージェント開発用のコンテナを起動する                       | [サンドボックスイメージ](sandbox.md)                                     |
| デーモンや EIP トランスポートを自分で運用する                | [設定とトランスポート](configuration.md)                                 |
| 共有デスクトップを表示・操作する                             | [Computer Use（デスクトップ操作）](computer-use.md)                      |
| コマンドの通信先を制限し、認証情報を注入する                 | [Session のエグレス制御](egress.md)                                      |
| アクセスできない原因やメソッドが利用できない理由を調べる     | [実行境界とトラブルシューティング](isolation.md)                         |
| Environment Provider を介して接続する                        | [Remote Envd](../environments/remote-envd.md)                            |
| EIP クライアントや Provider を実装する                       | [Python EIP クライアント](python-client.md)                              |
| Session や保持された出力を管理し、結果が不明な場合に対処する | [Session と出力](operations.md)                                          |

Device のリソース使用量サンプルとその鮮度、Prometheus や OTLP へのエクスポートについては、[監視とメトリクス](monitoring.md)を参照してください。

## Envd でできること

そのプラットフォームと適用中の設定で利用できる操作は、Session が公開するメソッドの一覧から確認できます。

- ファイルの読み取り、書き込み、検索、転送を行います。
- コマンドを実行し、入力の送信、出力の取得、プロセスの停止を行います。
- ポートの状態を確認し、開くまで待ちます。
- 有効化した[共有デスクトップ](computer-use.md)の画面を確認し、操作します。
- 操作の結果や失敗の詳細を確認したり、処理をキャンセルしたりします。

```mermaid
flowchart TB
    Host["Host または Environment Provider"] --> Client["EIP クライアント"]
    Client --> Carrier["stdio / HTTP / リバース WebSocket"]
    Carrier --> Daemon["Device（単一の世代）"]
    Daemon --> SessionA["Session A: 作業ディレクトリは固定"]
    Daemon --> SessionB["Session B: 作業ディレクトリは固定"]
    SessionA --> Files["Device のファイルシステム"]
    SessionB --> Files

    class Host app
    class Client,Daemon a13n
    class Files store
```

1 つのデーモンが、1 つの Device 上で複数の Session を扱います。各 Session には固定の作業ディレクトリがあり、自身の操作、プロセス、出力、転送、実行の証跡を管理します。各 Session は Device のファイルシステムを共有し、作業ディレクトリを指定してもファイルへのアクセス範囲は制限されません。互いに信頼できないワークロードは、Host 側で実行境界を分けて配置してください。

## Local Envd を試す

リポジトリの [Environment Provider サンプル](../environments/examples.md#local-envd)を実行し、専用の Envd Device を通じてファイルを読み書きします。Rust と、Python 3.13 を利用できる `uv` が必要です。このサンプルにモデルやクラウドアカウントは不要です。

1. リポジトリのルートで、Python クライアントと同じチェックアウトから Envd をビルドします。
2. サンプルのプロジェクトに移動し、ロックファイルに従って依存関係をインストールします。
3. ビルドしたバイナリを指定して、Local Envd のサンプルを実行します。

```bash
cargo build --locked --package a13n-envd
cd examples/environment-provider
uv sync --locked
uv run environment-provider-example local_envd \
  --executable ../../target/debug/a13n-envd
```

サンプルは stdio 経由で通信する専用のデーモンを起動し、Session を 1 つ開きます。`provider-example.txt` を書き込んで読み戻したあと、実行スコープを閉じてもワークスペースが残っているかどうかを表示します。サンプルが終了すると、`LocalEnvdProviderRuntime` がデーモンを停止します。

エージェントから同じ経路を使うには、`EnvironmentSource` から Local Envd のコネクターを返し、`DynamicEnvironmentCapability` を有効にします。手順は [Harness との統合](../a13n-harness/environments.md)を参照してください。実行時のユーザー ID、サンドボックスのアクセス許可、エグレス、実行ファイルのルートディレクトリ、シェルプロファイル、各種上限は、ランタイムの `LocalEnvdLaunchConfiguration` で設定します。[実行境界](isolation.md)と [Session の認証情報参照](../environments/remote-envd.md#session-egress-and-credential-references)も参照してください。

## ライフサイクルと所有権

Host は複数の実行で同じ `LocalEnvdProviderRuntime` を再利用できます。各実行は自身の Session を開き、作業ディレクトリ、必要なメソッド、利用準備が整っていることを確認します。接続先を検出するだけなら Session は開きません。ある実行を終了またはキャンセルしても、正常な共有 Device はほかの実行から引き続き利用できます。Device を閉じるのはランタイムの所有者です。詳しくは[デーモンのライフサイクル](configuration.md#lifecycle-and-ownership)を参照してください。

## リファレンス

| トピック                                                                    | ガイド                                                                        |
| --------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| <span id="build-the-matching-binary"></span>対応するバイナリのビルド        | [対応するバイナリのビルド](installation.md#build-the-matching-binary)         |
| <span id="install-a-published-binary"></span>公開済みバイナリのインストール | [公開済みバイナリのインストール](installation.md#install-a-published-binary)  |
| <span id="isolation-behavior"></span>分離の仕組み                           | [分離の仕組み](isolation.md#isolation-behavior)                               |
| <span id="minimal-standalone-configuration"></span>スタンドアロンの最小構成 | [スタンドアロンの最小構成](configuration.md#minimal-standalone-configuration) |
| <span id="enable-commands"></span>コマンド実行の有効化                      | [コマンド実行の有効化](configuration.md#enable-commands)                      |
| <span id="carrier-profiles"></span>トランスポートのプロファイル             | [トランスポートのプロファイル](configuration.md#carrier-profiles)             |
| <span id="validate-from-this-repository"></span>このリポジトリを使った検証  | [このリポジトリを使った検証](isolation.md#validate-from-this-repository)      |
| <span id="troubleshooting"></span>トラブルシューティング                    | [トラブルシューティング](isolation.md#troubleshooting)                        |
| <span id="references"></span>参考資料                                       | [参考資料](isolation.md#references)                                           |
