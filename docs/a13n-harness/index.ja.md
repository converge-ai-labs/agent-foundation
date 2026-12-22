---
title: Harness
sidebarTitle: 概要
description: Harness は、Python アプリケーションに組み込めるオープンソースのエージェントハーネスです。ツールの組み合わせ、CodeAct、サブエージェント、永続化できる状態を使って、AIエージェントを型安全に実行できます。
---

**Harness**（`a13n-harness`）は、Agent Foundation の中核を担う、組み込み可能な Python エージェント SDK です。指示、モデル、型付きツール、Capability を定義すると、Harness が Python プロセス内で推論とツール呼び出しのループを実行します。結果として、検証済みの出力と、次のターンに引き継げるシリアライズ可能な `HarnessState` を返します。

まずは[クイックスタート](getting-started.md)で、エージェントをオフラインで動かし、同じスレッドで複数ターンを続けてみましょう。イベントの逐次配信と、実際のモデルプロバイダーへの接続も試せます。

## 基本の実行ループ

次の4つのガイドを順に進めると、本番運用に向けた一通りの組み込みができます。

| ステップ                                         | 実装するもの                                                                | 確認できること                                                                |
| ------------------------------------------------ | --------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| 1. [クイックスタート](getting-started.md)        | 決定的なオフラインモデルを使う `ExecutableAgent`                            | 同じスレッドで2ターン実行し、テキストイベントをリアルタイムで受け取る         |
| 2. [ツールと依存関係](tools-and-dependencies.md) | 実行（Run）ごとの `AgentContext` にアクセスする、型付きの Python 関数ツール | エージェントが `double(4)` を呼び出し、注入されたリクエストのメタデータを使う |
| 3. [状態と再開](state-and-resume.md)             | プロセスが再起動しても残る JSON チェックポイント                            | ディスクから `HarnessState` を復元し、同じスレッド ID で会話を続ける          |
| 4. [テスト](testing.md)                          | `FunctionModel` と `TestModel` を使った決定的な単体テスト                   | ネットワークを使わずに、ツール呼び出し、構造化出力、ポリシーを検証する        |

```mermaid
flowchart TB
    Spec["AgentSpec と Capability を定義"] --> Build["再利用可能な ExecutableAgent を構築"]
    Build --> Run["RunBindings を渡して run() または stream() を呼び出す"]
    State["前回の HarnessState"] --> Run
    Run --> Result["ステータスと型付き出力を確認"]
    Result --> Save["返された HarnessState を永続化"]
    Save --> State

    class Spec,Build,Run a13n
    class State,Save store
    class Result success
```

`HarnessBuilder` で `ExecutableAgent` を一度だけ構築します。最終結果だけが必要なら `await executable.run(...)`、リアルタイムのイベントが必要なら `async with executable.stream(...)` を使います。会話を続けるときは `previous_state` を渡します。実行ライフサイクル全体は、[エージェントと実行](agents-and-runs.md)を参照してください。

## 3つのライフサイクル

Harness は、ビルド時の定義、各実行で有効な権限、持ち運べる会話状態を分離します。マルチテナントの管理、認証情報、ストレージはアプリケーション側で管理できます。

| ライフサイクル                  | 主なオブジェクト                                 | 保持するもの                                                                                                         |
| ------------------------------- | ------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------- |
| **ビルド時（再利用可能）**      | `AgentSpec`、`AgentDefinition`、`HarnessBuilder` | 指示、出力型または JSON Schema、Python 関数ツール、静的な Capability、サブエージェント定義、プラグイン               |
| **実行時（ターンごとに用意）**  | `RunBindings`、呼び出し引数                      | 現在の呼び出し元の ID、実行時のモデルリゾルバー、許可済みの `Environment` マウント、MCP 接続、呼び出しの承認ポリシー |
| **継続時（ポータブルな JSON）** | `HarnessState`                                   | 変わらない `thread_id`、メッセージ履歴、バージョン管理された Capability の状態、ポータブルな環境状態                 |

認証情報、アクセスポリシー、データベースストレージはアプリケーションが管理します。各ターンで保存済みの `HarnessState` を読み込み、そのターンで認可した `RunBindings` と組み合わせてください。

## ツール、コンテキスト、Capability を追加する

必要な機能から順にエージェントへ追加できます。

| やりたいこと                                                                         | ガイド                                                                                                  |
| ------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------- |
| OpenAI、Anthropic、Gemini、Bedrock、Vertex、カスタムゲートウェイに接続する           | [モデル](models.md)、[認証と HTTP クライアント](model-authentication.md)                                |
| Python 関数を登録し、稼働中のアプリケーションサービスを注入する                      | [ツールと依存関係](tools-and-dependencies.md)                                                           |
| ユーザーへの質問や、慎重に扱うべきツール実行の承認を待って一時停止する               | [Human-in-the-loop](human-in-the-loop.md)、[マネージドツール](managed-tools.md#select-tool-permissions) |
| 呼び出し元のフロントエンドや外部ワーカーでツールを実行する                           | [クライアントツール](client-tools.md)                                                                   |
| Pydantic の出力を検証する、またはマルチモーダル入力を渡す                            | [入出力](inputs-and-outputs.md)、[マルチメディア理解](multimedia-understanding.md)                      |
| サンドボックス内で使えるファイル、シェル、デスクトップの各ツールをエージェントに渡す | [実行環境](environments.md)                                                                             |
| MCP サーバーや対話型の MCP Apps に接続する                                           | [MCP](mcp.md)                                                                                           |
| 必要に応じて `SKILL.md` の手順を読み込む                                             | [スキル](skills.md)                                                                                     |
| ネイティブの検出機能やグループ単位の検出で、数百のツールを扱う                       | [ToolSearch](tool-search.md)                                                                            |
| サブエージェントに委任する、または Python の CodeAct で複数のツールを連携させる      | [委任と CodeAct](delegation-and-codeact.md)                                                             |
| リアルタイムの双方向音声セッションを行う                                             | [Live](live.md)                                                                                         |
| 組み込みまたは独自の Capability を組み合わせる                                       | [Capability](capabilities.md)                                                                           |

## 長い会話と本番運用を管理する

| やりたいこと                                                                              | ガイド                                                                          |
| ----------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| 状態の保存、復元、分岐を行う、または中断されたツール呼び出しから復旧する                  | [状態と再開](state-and-resume.md)                                               |
| 長い履歴を圧縮し、コンテキストを絞り込み、作業メモやタスクを管理する                      | [コンテキスト](context.md)                                                      |
| スレッド間でファイルメモリやレコードメモリを共有する                                      | [メモリ](memory.md)                                                             |
| Harness を組み込んだマルチテナントのホストを設計する                                      | [ホスティング](hosting.md)、[プラグイン](plugins.md)                            |
| トークン数とリクエスト数に上限を設け、コストを計算する                                    | [使用量と上限](usage-and-limits.md)                                             |
| OpenTelemetry のトレースを書き出す、または AG-UI イベントをブラウザーにストリーミングする | [可観測性](observation.md)、[Stream Protocol](../a13n-stream-protocol/index.md) |

ターミナルとブラウザーからすぐに使える、Harness ベースの対話型ワークベンチについては、[Harness UI](../a13n-harness-ui/index.md)を参照してください。Console、RBAC、バックグラウンドワーカーを備えたセルフホストのマルチテナントプラットフォームについては、[Service](../a13n-service/index.md)を参照してください。

## そのまま動かせるサンプルプロジェクト

リポジトリの [`examples/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples) ディレクトリには、複数のファイルで構成されたサンプルアプリケーション一式があります。

| サンプル                                                                                                              | 確認できること                                                                 |
| --------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| [エージェントアプリケーション](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app)     | オフラインでのターンのストリーミング、チェックポイントの永続化、再起動後の復旧 |
| [環境プロバイダー](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider)      | Direct Local、Local Envd、Docker での実行ライフサイクル                        |
| [プラグイン](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)                         | 独自の Capability、Harness のミドルウェアプラグイン、環境の拡張                |
| [インストール型プロバイダー](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/provider-plugin) | 環境プロバイダーのパッケージ化と、Python のエントリーポイントを使った検出      |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/mcp-apps)                           | stdio 経由の MCP サーバーを使った、ブラウザー上の対話型ツール UI               |

## バージョン管理と仕様

このガイドは `main` ブランチに合わせて更新されます。クイックスタートでは PyPI で公開されている Harness パッケージをインストールします。`examples/` 以下の実行可能なサンプルは、それぞれ専用のロックファイルを使います。`a13n-harness` と `a13n-stream-protocol` は常に同じバージョンで同時にリリースされます。詳しいアーキテクチャ上の仕様は [`spec/a13n-harness/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-harness) を参照してください。
