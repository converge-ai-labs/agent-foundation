---
title: ツールと拡張の種類
description: スキル、Content Plugin、MCP サーバー、Connector、Python の Harness Plugin を比較し、ワークベンチに合った拡張方法を選びます。
---

Agent にツールを追加するには、まず誰がその機能を提供するかを確認します。組み込み機能の大半は、Agent の YAML で選択する **Capability** です。外部サーバーには **MCP** を使います。ファイルとシェルの操作をどこで実行するかは、Environment が決めます。

| やりたいこと                                     | 設定する項目                             | ガイド                                                        |
| ------------------------------------------------ | ---------------------------------------- | ------------------------------------------------------------- |
| ファイルを読む、コマンドを実行する               | Agent の `dynamic_environment`           | [ファイルとシェル](#files-and-shell)                          |
| Model のプロバイダーで検索・画像生成を行う       | ネイティブツールの Capability            | [ネイティブツール](native-and-web-tools.md)                   |
| 外部のツールサーバーに接続する                   | MCP リソースの登録と選択                 | [MCP セットアップ](mcp.md)                                    |
| 再利用できる指示を追加する                       | スキルまたは Markdown のサブエージェント | [スキルと Content Plugin](skills-and-content-plugins.md)      |
| 実行するマシンや隔離方法を変える                 | Environment プロファイル                 | [Environment](environments-and-projects.md)                   |
| インストール済みの Python ミドルウェアを追加する | Harness Plugin リソース                  | [プラグインファイル](#harness-plugin-and-run-extension-files) |

WebUI のインスタンス全体で使うアカウントには [Connector](connectors.md) を利用します。GitHub など特定サービス向けの連携では非公開でアカウントを設定でき、新規の WebUI ルート Run に自動で組み込まれます。Connector SDK のリモート MCP 対応は開発者向けライブラリです。任意の MCP サーバーの登録には、専用の MCP 設定を利用してください。ファイルで定義した MCP サーバーは、ターミナルでも Agent のリソースとして明示的に選びます。

## Agent の Capability

既存の [Agent](agents-and-subagents.md#create-an-agent-from-files) を使います。`a13n-harness-ui config path` を実行して設定ツリーを確認し、`configuration_path` に表示されたルート YAML と同じ階層の `agents/` 以下で、対象のファイルを編集します。

1. Agent の `capabilities` リストに必要な項目を追加します。無関係な項目は残し、同じ Capability がすでにある場合はその項目を編集します。
2. Capability の設定は、その項目の `configuration` マッピングに指定します。
3. `a13n-harness-ui config validate` を実行します。`valid` と併せて `capability_warnings` を確認してください。通常の Capability が利用できない場合や無効な場合、その項目だけがスキップされ、残りの設定は引き続き使える場合があります。
4. Agent と新しい会話を始め、対象機能を使うよう依頼して、実際のツール結果を確認します。設定の検証に加え、ツールを呼び出すテストプロンプトで接続と Model の対応状況も確認してください。

設定のスキーマはインストール済みの Capability が定義します。YAML はカタログのキーで実装を選択します。Python コードのインストールや任意のモジュールのインポートには使えません。権限・レビュー用の Capability は通常の選択メニューには表示されません。シェルレビューは以下のルート設定のショートカットを使って設定してください。Agent に明示的に定義してある権限ポリシーも引き続き使えます。

### ファイルとシェル

Agent ファイルに以下を追加します。

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
```

必要なファイル操作やシェル操作を許可する [Environment](environments-and-projects.md) を選びます。変更を依頼する前に、Agent に作業ディレクトリの一覧を表示させてください。ツールを使うには、Capability とその操作に対応する Environment の両方が必要です。ルートのツール設定で全体を無効にすることもできます。

Agent の `tools` リストを使うと、公開するツールを名前の完全一致でさらに絞り込めます。`glob`、`grep`、`ls`、`view` だけを公開するには、[読み取り専用の補助 Agent の例](agents-and-subagents.md#write-a-markdown-subagent)を参照してください。

### シェルレビュー

シェルのリクエストをレビューするには、**ルートの** `a13n-harness-ui.yaml` に次の設定を追加します。`model-review` は既存の Model の ID です。

```yaml title="a13n-harness-ui.yaml — merge fragment"
security:
  shell_review:
    enable: true
    model: model-review
    risk_threshold: high
```

設定を検証してから、新しい Run でポリシーの動作を確認します。ルートのレビュー設定は対応するシェルレビューの項目を上書きし、無関係な Agent のルールは維持します。`enable: false` にしても、Agent で明示したポリシーは変わりません。レビューはリクエストを評価し、Environment は実行を隔離します。承認の動作、エラー時の方針、Guardian の連携は[シェルレビューのレシピ](configuration-recipes.md#configure-shell-review)を参照してください。

### コンテキスト管理

Agent がコンテキストを監視し、引き継ぎのために要約し、長い履歴を圧縮できるようにするには、次の項目を追加します。

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: runtime_context
    configuration: {}
  - capability: handoff
    configuration: {}
  - capability: compaction
    configuration: {}
```

コンテキスト予算は Model の `model_characteristics` に一度設定します（[Model の予算](models-and-authentication.md)を参照）。Agent に伝える予算を上書きするには `runtime_context.configuration.context_window_tokens` を、履歴を圧縮するタイミングを上書きするには `compaction.configuration.trigger_tokens` を設定します。

引き継ぎには `handoff.configuration` 以下に 2 種類の通知設定があります。`summary_reminder_tokens` はツールの結果が返った後に通知するトークン数を指定します（`0` は毎バッチ、`null` は通知なし）。`new_task_summary_reminder_threshold` は、[新しいタスクに対するインスタンスのしきい値](webui.md#organize-projects-and-work-in-a-conversation)を `0.75` のような割合で上書きします。`null` なら、その Agent で新しいタスクの通知を無効にします。`include_summary_reminder: false` にすると、`summarize` ツールを引き続き使いながら両方の通知を無効化できます。

### 同じ操作の繰り返しを検出する

ループ検出はオプトイン機能です。Agent のファイルにネイティブの Capability を追加します。

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: DetectLoops
    configuration:
      action: nudge
```

`nudge` は、同じ呼び出しや結果、交互に現れる呼び出し、同じテキストの繰り返しを検出し、Model に別の手順を試すよう促します。検出時に Run を失敗させるには `action: error` を指定します。意図的なポーリングには、しきい値や検出ウィンドウを広げるか、`repeated_call_threshold: null` と `repeated_result_threshold: null` を設定します。検出対象はモデルレベルの呼び出しで、CodeAct 内部のホスト呼び出しは含まれません。継続や復旧を含むネイティブ Model の試行ごとに、カウントはリセットされます。厳密な予算には使用量の上限を活用してください。デフォルトや Python での組み合わせ方は [Harness のループ検出](../a13n-harness/capabilities.md#detect-repeated-action-loops)を参照してください。

### タスク・質問・CodeAct

Harness UI はデフォルトで `file_context` と `working_state` を追加します。ルートで有効化すると `user_interaction` と `codeact` も追加されます。スキル、Web アクセス、引き継ぎ、自動圧縮などを使うには Agent 側で指定してください。[コンテキストの復旧](configuration.md#context-recovery)は自動圧縮とは独立してデフォルトで有効です。

| 機能           | 設定                                                                                                                 | 確認方法                                                                        |
| -------------- | -------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| タスクとノート | デフォルトの `working_state` を使います。ノートを無効にするには `configuration: {notes_enabled: false}` を明示します | タスクリストを依頼し、F2 で保存されたタスク情報を確認します                     |
| 選択式の質問   | ルートの `tools.enable_ask_user_question`                                                                            | 質問を出すと、回答を待つために一時停止できます                                  |
| CodeAct        | ルートの `tools.enable_codeact`                                                                                      | Agent が `run_code` や `run_program` で対応ツールの呼び出しを組み合わせられます |

質問と CodeAct の有効・無効は、Agent が明示的に選んだ場合にも適用されます。CodeAct は制限付きの Python を実行し、既存の権限に従ってツールを通じた副作用を起こします。`store`、`load`、`forget` は明示的な JSON 状態を管理し、保存済みのキー名はコンテキストに表示されます。状態の上限を調整するには `codeact` Capability の `max_state_bytes` と `max_state_entries` を設定します。[ルートのツール設定](configuration.md#built-in-tools-and-subagents)と[質問への対応](everyday-use.md#approvals-and-questions)を参照してください。

## ネイティブ検索と画像生成

Model のプロバイダーが提供するツールには、[ネイティブ検索と画像生成のレシピ](native-and-web-tools.md#native-search-and-image-generation)を使います。これらの Agent 側の指定は、ホスト側の Web 検索・スクレイピングのプロバイダー設定とは独立しています。

## MCP サーバー

[MCP のセットアップ](mcp.md)に従ってサーバーリソースを作り、ID を選択し、ツールの呼び出しを一つ試してください。リソースファイルの作成とサーバーの選択は別々に行います。

### MCP フィールドのリファレンス

コマンド、HTTP、認証、接続の保持期間は [MCP フィールドのリファレンス](mcp.md#mcp-field-reference)を参照してください。

## スキル

再利用可能な手順や参照資料を追加するには、[スキルと Content Plugin](skills-and-content-plugins.md) を参照してください。`skills` Capability を選び、Environment からソースを読めるようにします。スキルの検出によって Agent は資料を読めるようになります。実行時には Agent に設定したツールと権限を使います。

## Content Plugin

Content Plugin は編集可能なスキルと Markdown のサブエージェントをまとめたものです。[パッケージをインストール](skills-and-content-plugins.md#install-a-content-plugin)し、必要なコンテンツを選択して、新しい Run で試します。[アンインストール](skills-and-content-plugins.md#remove-a-content-plugin)すると、ローカルの編集も含めてインストール先のディレクトリが削除されます。独自のパッケージを配布するには[リポジトリの形式](skills-and-content-plugins.md#author-a-content-plugin-repository)を参照してください。

## Harness Plugin と Run Extension のファイル

これらのリソースで、インストール済みの Python 連携を選択できます。ファイルを書く前に、Harness UI と同じ Python 環境に連携用パッケージをインストールし、そのドキュメントでファクトリーキーと設定のスキーマを確認してください。

1. 選択中のルート YAML と同じディレクトリの `extensions/` 以下にリソースファイルを作成します。
2. 使用する Agent、Project、ルートのデフォルトのいずれかで、リソース ID を選択します。
3. `a13n-harness-ui config validate` を実行し、不足しているファクトリーや無効な設定を修正します。
4. その選択で新規スレッドを開始し、連携先のドキュメントにある動作を確認します。

次のテンプレート内の `vendor.memory` と `configuration` を、インストールした連携のファクトリーキーと設定に置き換えます。

```yaml title="extensions/memory.yaml — template; replace factory key"
schema_version: "1"
kind: harness_plugin
id: plugin-memory
name: Memory integration
plugin_key: vendor.memory
configuration: {}
```

このリソースを使うには、他の選択済み ID を保ったまま `harness_plugins: [plugin-memory]` を Agent に追加します。新規作成時のデフォルトを変えても、既存のスレッドは保存済みのプラグイン選択を保持します。

| リソースの `kind`           | ID の接頭辞    | 必須の実装キー                | 設定                                                                           | 選択場所                                                                          |
| --------------------------- | -------------- | ----------------------------- | ------------------------------------------------------------------------------ | --------------------------------------------------------------------------------- |
| `harness_plugin`            | `plugin-`      | `plugin_key`                  | `configuration`（デフォルトは `{}`）                                           | Agent またはルートの `defaults.harness_plugins`                                   |
| `environment_run_extension` | `extension-`   | `extension_key`               | `configuration`（デフォルトは `{}`）                                           | 新しいスレッド向けの Project またはルートの `defaults.environment_run_extensions` |
| `environment_profile`       | `environment-` | `provider_key`、`adapter_key` | `provider_configuration`、`adapter_configuration`（いずれもデフォルトは `{}`） | Environment の選択                                                                |

いずれにも `schema_version: "1"`、`kind`、`id`、`name` が必要です。シークレットは連携側の認証情報参照用フィールドから参照し、YAML に平文のキーを置かないでください。プロバイダーの設定手順は [Environment のカスタムプロファイル](environments-and-projects.md#custom-environment-profiles)を参照してください。
