---
title: エージェントと会話
description: Service、Harness、Harness UI で共通するエージェント、スレッド、実行、人による承認、永続化された状態の関係を解説します。
---

Service、Harness UI、Harness を組み込んだアプリケーションは、同じ実行モデルを使います。どの製品もエージェントを Harness で動かすので、ある製品で会話の仕組みを理解すれば、ほかの製品でもその知識を活かせます。

| 概念                        | ライフサイクルでの役割                                                                                    |
| --------------------------- | --------------------------------------------------------------------------------------------------------- |
| **エージェント（Agent）**   | モデル、指示、ツール、ケイパビリティを組み合わせ、タスクの進め方を定義します。                            |
| **スレッド（Thread）**      | 1 つの会話について、メッセージを順番どおりに記録し、別の実行へ引き継げる機能ごとの状態を保持します。      |
| **実行（Run）**             | 新たな入力を処理する、または人の判断を受けて再開する 1 ターン分の処理です。完了するとスレッドが進みます。 |
| **実行環境（Environment）** | ファイルやコマンドのツールが操作するファイルシステム、シェル、プロセス、デスクトップを提供します。        |
| **メモリ（Memory）**        | スレッドやセッションをまたいで、共有の知識、設定の好み、メモを保持します。                                |

## エージェントを選ぶ

会話を始めるときは、エージェントの定義を選ぶか、新しく組み立てます。

- **Service：** Console でワークスペース内のエージェントを選ぶか、API に `agent_id` を渡します。設定を変更するたびに変更不能なリビジョンが保存されるので、進行中の実行の再現性を保てます。[Service の会話の仕組み](../a13n-service/core-concepts.md#choose-an-agent)を参照してください。
- **Harness UI：** ターミナルの `/agent` または WebUI の Agent セレクターで、[インスタンス設定](../a13n-harness-ui/configuration.md)に登録したエージェントを選びます。
- **Harness（Python SDK）：** Python プロセスで `AgentSpec`（または `AgentDefinition`）を構成し、`HarnessBuilder` で再利用可能な `ExecutableAgent` を作ります。[エージェントと実行](../a13n-harness/agents-and-runs.md)を参照してください。

## 会話を始める

メッセージを送ると、ホストが新規または既存のスレッドで実行を開始します。

- **Service：** [Console](../a13n-service/core-concepts.md#start-a-conversation)、または [Service SDK や HTTP API](../a13n-service/connect-application.md) から入力を送ります。イベントをリアルタイムで受け取ることも、実行の状態をポーリングすることもできます。
- **Harness UI：** [TUI](../a13n-harness-ui/everyday-use.md) または [WebUI](../a13n-harness-ui/webui.md) を使います。会話は共通のローカルストアに保存されるので、ターミナルで始めた作業のファイルや差分をブラウザーで確認できます。
- **Harness（Python SDK）：** 最終結果を受け取るには `await executable.run(...)` を呼び出します。モデルのテキスト生成やツール呼び出しを随時確認するには `async with executable.stream(...)` でイベントを取得します。

## 質問に答える・ツール実行を承認する

エージェントは、ユーザーに確認したいことがあるとき、影響のあるツールの実行に承認が必要なとき、外部クライアントのツール結果を待つときに、実行を一時停止できます。

- **Service：** Console は[未回答の質問と承認依頼](../a13n-service/core-concepts.md#answer-a-question-or-approve-a-tool-call)を操作可能なカードで表示します。API クライアントは実行の `pending` リクエストを読み取り、すべての応答をまとめて `/resume` に送ります。
- **Harness UI：** 判断を求めるカードが TUI の入力欄や WebUI のスレッドに表示されます。今回だけ許可する、理由を添えて拒否する、ツールの引数を修正して続ける、といった操作ができます。
- **Harness（Python SDK）：** [対話ハンドラー](../a13n-harness/human-in-the-loop.md)と[ツール実行の承認ポリシー](../a13n-harness/managed-tools.md)を設定します。一時停止した `HarnessState` を保存しておき、後で `DeferredToolResume` で再開することもできます。

## 後で続きから再開する

会話の状態は実行中の計算リソースと切り離して保存されるので、再起動後もスレッドを再開できます。

- **Service：** [スレッドの履歴](../a13n-service/core-concepts.md#continue-later)を PostgreSQL に、実行のチェックポイントをオブジェクトストレージに保存します。スレッドには共有の [Memory Space](../a13n-service/memory.md) を関連付けられます。
- **Harness UI：** 会話とチェックポイントはローカルの SQLite ストアに自動保存されます。TUI では `/resume` を使い、WebUI では保存済みのスレッドを選びます。
- **Harness（Python SDK）：** 実行ごとにシリアライズ可能な `HarnessState` が返ります。メモリ上の状態を `previous_state` として次の実行に渡すか、JSON にシリアライズしてデータベースに保存し、[プロセスの再起動後に再開](../a13n-harness/state-and-resume.md)します。

## 必要に応じて実行の詳細を調べる

ツール呼び出しをデバッグしたり、トークン使用量を調べたり、障害復旧の状況を確認したりするには、次の方法があります。

- **Service：** サブエージェントへの委譲を含む関連スレッドを **セッション** にまとめ、個々の **実行** とワーカー側の **試行** を記録します。Console の Debug ビューを開くか、[Service の会話の仕組み](../a13n-service/core-concepts.md#understand-execution-when-you-need-it)を参照してください。
- **Harness UI：** TUI では `Ctrl+O` でツールの引数や差分の全体表示を切り替えられます。コストは `/usage`、子タスクは `/subagents` で確認でき、構造化トレースも参照できます。
- **Harness（Python SDK）：** [OpenTelemetry と観測フック](../a13n-harness/observation.md)を設定します。[Stream Protocol](../a13n-stream-protocol/index.md) を使えば、実行ストリームをフロントエンドで扱える AG-UI イベントに変換できます。

内部の状態遷移、ストレージの構造、リースによるフェンシング、複数レイヤーでのクラッシュ復旧については、[プラットフォームアーキテクチャの詳細](architecture.md)を参照してください。
