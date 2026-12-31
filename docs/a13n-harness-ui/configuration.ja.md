---
title: 設定リファレンス
description: Harness UI のルートファイル a13n-harness-ui.yaml、リソースの配置、設定の優先順位、組み込みツール、メモリ、WebUI のサーバー設定を説明します。
---

Harness UI は一つのルートファイル（`a13n-harness-ui.yaml`）と、同じディレクトリにあるリソース用ディレクトリ（`models/`、`agents/`、`projects/`、`devices/`、`mcp_servers/`、`subagents/`、`web_providers/`）を読み込みます。

## 設定ファイルを探して検証する

```console
a13n-harness-ui config path
a13n-harness-ui config validate
```

デフォルトのルートのパスは `~/.a13n-harness-ui/a13n-harness-ui.yaml` です。別の設定ツリーを使うには、サブコマンドの前に `--config /path/to/a13n-harness-ui.yaml` を指定します。

`config path` は YAML を読み込まずにパスを解決します。`config validate` は指定した設定ファイルとインストール済みの拡張機能を検証します。どちらのコマンドも App の起動、ログイン情報の取り込み、データディレクトリの変更は行いません。`config show` と `config subagents` は App を起動し、受け入れ済みの設定を読み込みます。

| リソースのディレクトリ・ファイル | 管理する設定                                                                                               |
| -------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `models/*.yaml`                  | [プロバイダーへの接続、認証情報、リクエスト設定](models-and-authentication.md#model-file-reference)        |
| `agents/*.yaml`                  | [指示、Model の選択、Capability、子 Agent](agents-and-subagents.md#agent-file-reference)                   |
| `web_providers/*.yaml`           | [ホスト側の検索・スクレイピングで再利用するアカウント](native-and-web-tools.md#web-provider-accounts)      |
| `subscription_groups/*.yaml`     | [アカウントの優先順を持つサブスクリプショングループ](models-and-authentication.md#account-store-locations) |
| `projects/*.yaml`                | [作業ルート、Device のバインド、デフォルト設定](environments-and-projects.md#project-file-reference)       |
| `devices/*.yaml`                 | [リモートの Envd Device への接続](environments-and-projects.md#add-device-bindings)                        |
| `mcp/*.yaml`                     | [MCP サーバーの定義](mcp.md#mcp-field-reference)                                                           |
| `subagents/*.md`                 | [Markdown で定義する軽量なサブエージェント](agents-and-subagents.md#write-a-markdown-subagent)             |
| `AGENTS.md`                      | [Agent へのグローバルな指示](agents-and-subagents.md#instructions-and-guidance)                            |

## 優先順位と変更が反映されるタイミング

新しい会話のデフォルトは、**CLI・UI で明示的に選んだ値 → Project のデフォルト → Agent のデフォルト → ルートの `defaults`** の順で決まります。実行中の Run は開始時に取り込んだ設定を維持します。設定の変更は次の Run から適用されます。

Harness UI の既定値は `run_configuration.private_network_access: allow_local` です。ネイティブチャットはローカルモデルやツールに接続できます。直接接続を公開アドレスに限定するには、ルート設定で `deny` を指定します。Agent の YAML リソースでは最上位に `private_network_access` を設定できます。Thread に同じフィールドを設定すると Agent より優先されます。`null` を指定すると上位の設定を継承します。変更は以降の Run に適用されます。

## 最小限のルートファイル

```yaml title="a13n-harness-ui.yaml"
schema_version: "1"
defaults:
  agent: agent-coder
  environment_profile: environment-native
```

## 組み込みツールとサブエージェント

```yaml title="a13n-harness-ui.yaml — tools, input, and subagents"
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  enable_codeact: true
  execution:
    mode: auto
    foreground_wait_seconds: 5
  interaction_timeout_seconds: 120
input:
  steering_mode: immediate # or queued
agent_creation:
  allowed_agents: null # omit/null for all agents, [] to disable, or list IDs
  default_agent: null
  allowed_models: [model-primary]
  default_model: model-primary
subagents:
  include: [explorer, code-reviewer, executor]
  max_concurrent: 8
  dynamic:
    enabled: true
```

- `tools.enable_ask_user_question` / `enable_codeact`：自動選択時と Agent で明示的に指定した場合の両方に適用する、グローバルな有効・無効の設定です。
- `tools.ask_user_question_mode`：`async`（デフォルト）では、[WebUI](webui.md#pending-questions-approvals-and-external-results) や[ターミナル](everyday-use.md#approvals-and-questions)で回答する間も対話型の Agent が作業を継続します。質問時に Run を一時停止するには `sync` を選びます。WebUI では **Settings → Chats** でモードを変更できます。
- `tools.execution`：既定の `mode: auto` では、CodeAct や下流の MCP 呼び出しなど、対応するホストツールが 5 秒後にバックグラウンドへ移ります。ネイティブと ACP の両方のエージェントに適用されます。`mode: inline` にすると待機を続けますが、プロセスで実行する Shell は引き続き `foreground_wait_seconds` 後にバックグラウンドへ移ります。
- `input.steering_mode`：`immediate`（デフォルト）はモデルの生成を中断するか、対応するツールの待機を解除します。`queued` は次に安全に入力を取り込める時点で指示を渡します。
- `agent_creation`：Agent 自身が作成を行う場合に使える Agent と Model、およびそのデフォルトを管理します。旧 `subagents.dynamic.{allowed_models, default_model}` の値は、競合チェックのうえ読み込み時に `agent_creation` に取り込まれ、WebUI での保存時に自動移行されます。

Model、ネイティブ Agent、ACP Agent の YAML は、いずれも任意の `description`（最大 2048 文字）に対応します。リソースが適しているタスクを説明し、実行時の指示は Agent の `instructions` フィールドに記述してください。

## シェルレビューのショートカット

ルートと子の Run から行われる `environment.shell_exec` の呼び出しを LLM で自動レビューします。

```yaml title="a13n-harness-ui.yaml — security.shell_review"
security:
  shell_review:
    enable: true
    model: model-reviewer
    risk_threshold: extra_high
    on_flagged: approval_required
    on_error: allow
```

承認のしきい値と Codex Guardian の連携については、[シェルレビューの設定](configuration-recipes.md#configure-shell-review)を参照してください。

## コンテキストの復旧

自動コンテキスト復旧はデフォルトで有効です。事前のコンテキスト圧縮とは独立して、プロバイダー側でコンテキストウィンドウを超過した際に復旧します。

## 表示設定

インスタンスの表示設定と通知音は、`a13n-harness-ui.yaml` または **Settings → General** で設定します。

インスタンス全体の Inbox オプション（`inbox.enabled` と `inbox.auto_mark_read`、どちらもデフォルトは `true`）は、`a13n-harness-ui.yaml` または **Settings → Chats → Inbox** で設定します。個々の設定の動作は [Inbox を読む](webui.md#read-your-inbox)を参照してください。

## 次のメッセージの候補

**Settings → Chats → Context & follow-ups** を開いて **Suggest follow-ups** をオンにします。応答の後、空の入力欄に候補が表示されることがあります。Tab で入力し、Escape で非表示にします。送信は自分で決められます。

ネイティブのチャットでは、直前の応答のモデルとコンテキストを使用します。ACP のチャットでは **ACP follow-up model** を選びます。Harness UI は、会話の短い抜粋、スレッドとタスクの概要、有効なメモリから選んだ抜粋をモデルに送ります。ユーザーが入力したテキストが会話にない場合は、言語選択の手がかりとしてグローバルガイダンスの短い抜粋も送ります。コーディネーターのワーカーのチャットでも候補が必要なら、**Suggest follow-ups in Coordinator workers** をオンにします。これらの設定は `a13n-harness-ui.yaml` の `input_prediction.enabled`、`input_prediction.model`、`input_prediction.include_workers` に対応します。

## チャットのタイトル

**Settings → Chats → Chat titles** を開き、タイトル生成用のモデルを選ぶか、「英語で 5 語以内」のような指示を与えます。新しいチャットと **Rename chat → Generate title** は同じ指示（`a13n-harness-ui.yaml` の `chat_title_instructions`）を使います。自動生成をオフにしても **Generate title** は使えます。

タイトルを生成する際は、グローバルの `AGENTS.md` から最大 4,000 文字を参照用にモデルへ送ります。独自の指示がなければ、メッセージの言語に合わせてタイトルを生成します。画像だけの場合など、言語が明確でないときに限り、グローバルのコミュニケーション言語の設定を使います。

チャットタイトルの URL ヒントは、Run がプライベートネットワークを許可している場合でも公開アドレスだけを使い、Run のホストルールに従います。

## チャットの保存期間

Harness UI は、対象となるチャットを 30 日間利用しないとアーカイブし、アーカイブ後 7 日が経過した対象チャットを完全に削除します。期間は **Settings → Chats → Chat retention** またはルート YAML の `thread_retention.archive_after_days` と `thread_retention.delete_after_archive_days` で変更できます。それぞれの日数には正の整数か `never` を指定します。受理された設定は次のメンテナンスから適用されます。

ピン留めやスター付きのチャット、未処理の **Needs you** 項目、有効な直接共有、未送信の下書き、スケジュールに関連するチャット、実行中の作業は対象外です。**Archived chats** で削除までの期間を確認できます。チャットを復元すると、未使用期間のカウントが再開します。

## ファイルメモリ

`memory/` 以下に保存する、グローバルおよび Project の Markdown メモリを有効にします。

```yaml title="a13n-harness-ui.yaml — memory"
memory:
  enabled: true
  auto_organize:
    enabled: true
    model: model-primary
```

メモリファイルや整理の履歴は WebUI の **Memory** パネルで確認できます。

## メディア理解と音声入力

- `media_understanding`（`image`、`audio`、`video`）：現在の Model がそのメディアを直接読めない場合に代わりに使う、保存済み Model の ID です。[メディア理解のデフォルト](models-and-authentication.md#media-understanding-defaults)を参照してください。
- `dictation`：Codex サブスクリプションまたは音声入力対応 Model による音声入力を **Settings → Chats → Dictation** で設定します（[音声入力](webui.md#voice-input)を参照）。

## ローカルの Envd ランタイム

管理対象またはカスタムの `a13n-envd` 実行ファイル、ローカルの Computer Use（`computer_use: true`）、リソース監視の間隔（`monitoring_interval_seconds: 60`、範囲は 10〜60）を `a13n-harness-ui.yaml` の `envd:` 以下で設定します。[ローカルの Envd の管理](environments-and-projects.md#manage-local-envd)を参照してください。

## ホストブラウザー

Chromium 実行ファイルのパスやサンドボックスフラグは、`a13n-harness-ui.yaml` の `browser:` 以下で上書きできます。[ホストブラウザー](host-browser.md)を参照してください。

## WebUI の許可オリジン

リバースプロキシの背後で WebUI を動かすときに、受け付ける `Host` / `Origin` のアドレスを制限します。

```yaml title="a13n-harness-ui.yaml — webui.allowed_origins"
webui:
  allowed_origins:
    - https://workbench.example.com
```

デフォルトの `[]` は待ち受けアドレスのみ許可し、`["*"]` はすべてのオリジンを許可します。[リバースプロキシ](running-webui.md#reverse-proxies-and-public-addresses)を参照してください。

## WebUI の Bot

オプションの常時稼働 Bot は `a13n-harness-ui.yaml` の `webui.bot:` 以下で設定します。[Bot](bot.md) を参照してください。

## MCP クライアントのホスト管理

- `mcp.host_owned_servers`：Run をまたいでクライアントの接続を維持する MCP サーバー ID のリストです。
- `mcp.protocol_overrides`：サーバー ID を `auto`、`legacy`、`2026-07-28` のいずれかに対応づけます。

## オブジェクトストア

Harness UI はスレッドごとのローカルのオブジェクトストアを自動的に保持します。これにより `object_ref_tools` 経由で、モデル履歴に base64 ペイロードを繰り返し含めることなく、メディアや大きな出力をツール呼び出し間で再利用できます。組み込み利用時は `HarnessUiSettings` の `ObjectStoreSettings` で設定できます。

## サブエージェントの詳細の保持期間

Harness UI は、実行を終えたサブエージェントの詳細な履歴と再開用チェックポイントを既定で 7 日間保持します。期限が切れても、実行ステータス、失敗情報、保存済みの最終回答は確認できます。作業を続けるには、保存済みの回答をコンテキストとして新しいサブエージェントに渡してください。

ルート YAML ファイルで正の整数の日数を指定します。期限切れを無効にするには `"never"` を指定してください。変更を反映するには Harness UI を再起動します。

```yaml
process:
  subagent_detail_retention_days: "never"
```
