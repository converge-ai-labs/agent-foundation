---
title: パッケージ一覧
description: PyPI の配布名、Python のインポートパス、ネイティブデーモン、各言語の SDK、実行可能なサンプル、リリースグループを確認できます。
---

Agent Foundation でインストールできるパッケージ、リポジトリ内のソースディレクトリ、実行できるサンプルアプリケーションをまとめています。構成に合った製品を選ぶには、[目的に合った使い方を選ぶ](choose-your-path.md)から始めてください。

## Python パッケージ

インストールにはハイフン区切りの PyPI 配布名（`a13n-harness` など）、モジュールのインポートにはアンダースコア区切りの名前（`a13n_harness` など）を使います。

| 配布名                 | リポジトリ内のパス              | 用途とドキュメント                                                                                                                                              |
| ---------------------- | ------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `a13n-harness`         | `packages/a13n-harness`         | [組み込み用の Python エージェント SDK](../a13n-harness/index.md)。エージェントの構成、ツール、ケイパビリティ、状態の永続化、実行環境プロバイダーを提供します。  |
| `a13n-stream-protocol` | `packages/a13n-stream-protocol` | [AG-UI ストリーム変換](../a13n-stream-protocol/index.md)。Harness の観測データを、チェックポイントから再生可能な型付きイベントに変換します。                    |
| `a13n-harness-ui`      | `packages/a13n-harness-ui`      | [ターミナルとブラウザーの対話型ワークベンチ](../a13n-harness-ui/index.md)。[組み込み用の Python App](../a13n-harness-ui/embedding.md) としても利用できます。    |
| `a13n-envd-client`     | `packages/a13n-envd-client`     | [Python EIP クライアント](../a13n-envd/python-client.md)。HTTP、WebSocket、標準入出力（stdio）経由で Envd のセッションと通信します。                            |
| `a13n-service`         | `packages/a13n-service`         | [セルフホスト型のマルチテナント対応エージェント基盤](../a13n-service/index.md)。Console、RBAC、Memory Space、スケジュール、永続実行を担うワーカーを提供します。 |
| `a13n-logging`         | `packages/a13n-logging`         | ライブラリと実行プログラム向けの[構造化ログ設定](../a13n-logging/index.md)です。                                                                                |

複数のバックエンドで共通の実行レイヤーを提供する [Environments](../environments/index.md) は、`a13n-harness` に含まれています。エージェントを動かすホストでも、単体の Python スクリプトでも利用できます。

## ネイティブデーモン（Envd）

**Envd**（`crates/a13n-envd`）は Rust 製の実行デーモンです。ファイル操作、シェルコマンド、バックグラウンドプロセス、保存された出力ストリーム、Computer Use（デスクトップ操作）、デバイステレメトリを EIP 経由で提供します。

- 単体やリモートのホストで使う場合は、[デーモンをインストール](../a13n-envd/installation.md)し、[サンドボックスとエグレスポリシーを設定](../a13n-envd/configuration.md)してから、[Python クライアント](../a13n-envd/python-client.md)で接続します。
- Harness や Harness UI でホストローカルの OS サンドボックスを使う場合は、`local_envd` プロバイダーを選びます。Harness UI は対応する同一バージョンの `a13n-envd` バイナリを自動で取得できます。

## Service SDK とリモート CLI

アプリケーションを稼働中の Service につなぐには、Python、TypeScript、Go、Rust の公式クライアントライブラリを利用できます。ターミナルでワークスペースを操作するには、Rust SDK のリポジトリから配布される `a13n-service-cli` を使います。

- インストール方法と各言語のクイックスタートは、[SDK と CLI](../a13n-service/sdks.md)を参照してください。
- 各エンドポイントのスキーマは、[Service HTTP API リファレンス](../a13n-service/api-reference/index.md)で確認できます。

## フロントエンドアプリケーション

| リポジトリ内のパス              | 用途                                                                                                             |
| ------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `frontend/apps/a13n-console`    | ワークスペース管理、Agent Composer、実行のデバッグに使う Service のブラウザーインターフェース（**Console**）     |
| `frontend/apps/a13n-harness-ui` | 会話、ファイルツリー、Git の差分、Live 音声モードを操作する Harness UI のブラウザーインターフェース（**WebUI**） |
| `frontend/packages/a13n-ui`     | 共有の React コンポーネントライブラリ、デザイントークン、ブランドアセット                                        |
| `frontend/apps/a13n-docs`       | `docs/` と `proto/a13n-service/openapi.json` をもとに Fumadocs で公開するドキュメントサイト                      |
| `frontend/apps/a13n-site`       | 公開ランディングページと技術ブログ                                                                               |

Console と WebUI のビルド済みブラウザーアセットは、`a13n-service` と `a13n-harness-ui` の Python wheel とソース配布に同梱されています。どちらも実行時に Node.js は不要です。フロントエンドのソースを開発する場合は、[`frontend/README.md`](https://github.com/converge-ai-labs/agent-foundation/blob/main/frontend/README.md)を参照してください。

## 実行できるサンプルプロジェクト

[`examples/`](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/README.md) には、単体で動かせるアプリケーション一式が揃っています。

| サンプルプロジェクト                                                                                                                          | 確認できること                                                                             |
| --------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| [エージェントアプリケーション](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/agent-app/README.md)                   | オフラインでの複数ターンのストリーミング、JSON による状態の永続化、再起動からの復旧        |
| [実行環境プロバイダー](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/environment-provider/README.md)                | Direct Local、Local Envd、Docker の実行先のライフサイクルとファイル・コマンド操作          |
| [ケイパビリティとプラグイン](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/plugins/README.md)                       | 独自のケイパビリティ、Harness プラグイン、実行環境プロバイダープラグイン、実行時の拡張機能 |
| [インストール済みのプロバイダープラグイン](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/provider-plugin/README.md) | 独自の実行環境プロバイダーをパッケージ化し、Python のエントリーポイントから検出する手順    |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/mcp-apps/README.md)                                         | ブラウザーに操作可能なウィジェットを表示する stdio 対応の MCP サーバーの実装               |

クラウドやコンテナ向けのスクリプトは、[実行環境のサンプル](../environments/examples.md)も参照してください。

## リリースグループとバージョン互換性

コンポーネントは、次のグループ単位でリリースします。

| リリースグループ                 | バージョンの取り決め                                                                                                                                          |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Harness と Stream Protocol**   | 常に完全に同じバージョンで同時にリリースします。`a13n-stream-protocol` は対応する `a13n-harness` のバージョンを完全一致で固定します。                         |
| **Envd と `a13n-envd-client`**   | Rust バイナリ、コンテナイメージ、Python クライアントを、常に完全に同じバージョンで同時にリリースします。                                                      |
| **Service、Harness UI、Logging** | それぞれ独自のペースでリリースします。パッケージメタデータには、レビュー済みの Harness グループのバージョンと、互換性のある依存バージョンの範囲を指定します。 |

開発への参加方法やリポジトリの責務の境界については、[コントリビューションガイド](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md)と[リポジトリモデルの仕様](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md)を参照してください。
