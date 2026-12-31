---
title: Agent とサブエージェント
description: YAML でカスタム Agent を、Markdown で軽量なサブエージェントを定義します。役割ごとの指示やツールの権限を設定し、親のモデルを引き継ぐか専用モデルを指定できます。
---

**Agent**（`agents/*.yaml`）には、Model、指示、Capabilities を設定でき、必要に応じてサブエージェントも追加できます。まずはルート Agent を一つ用意し、特定のタスクを任せたいときに、組み込み・動的・カスタムのサブエージェントを追加します。

## ファイルから Agent を作成する

`a13n-harness-ui config path` を実行して、設定ディレクトリ（通常は `~/.a13n-harness-ui/`）の場所を確認します。

1. **Model を作成します。** [セットアップ](setup.md)で作成した Model の ID を再利用することもできます。

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  env: OPENAI_API_KEY
```

2. `agents/coder.yaml` に**ルート Agent を作成します。**

```yaml title="agents/coder.yaml"
schema_version: "1"
kind: agent
id: agent-coder
name: Coding agent
model: model-primary
instructions: |
  Make focused changes. Read the relevant code first, validate the changed
  behavior, and report the result.
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
subagents: []
```

3. **設定を検証して起動します。**

```console
a13n-harness-ui config validate
cd /absolute/path/to/your-repository
a13n-harness-ui --agent agent-coder
```

この Agent をデフォルトにするには、`a13n-harness-ui.yaml` に `defaults: {agent: agent-coder}` を設定します。

## 外部の ACP Agent を追加する

WebUI のセットアップウィザードで **External CLI agents (ACP)** を開き、Antigravity、Claude Code、Codex などのプリセットを選びます。**Settings → Agents** から追加することも、ターミナルで `a13n-harness-ui setup` を実行することもできます。`agy acp` を使うには、Harness UI の Host に [Antigravity CLI](https://antigravity.google/docs/getting-started?tab=cli) をインストールしてください。

Claude Code と Codex では、Host の `PATH` にインストール済みのアダプターがあれば、そちらが優先されます。**Can run with npx** と表示されたら、**Check connection** を選んでアダプターを起動します。初回の確認ではパッケージがダウンロードされ、数分かかる場合があります。どちらのアダプターにも対応する CLI が同梱されています。Claude Code のアダプターには Node.js 22 以降が必要です。

| プリセット                                                             | Harness UI の Host で実行するインストールコマンド      | ACP の実行ファイル |
| ---------------------------------------------------------------------- | ------------------------------------------------------ | ------------------ |
| [Claude Code](https://github.com/agentclientprotocol/claude-agent-acp) | `npm install -g @agentclientprotocol/claude-agent-acp` | `claude-agent-acp` |
| [Codex](https://github.com/agentclientprotocol/codex-acp)              | `npm install -g @agentclientprotocol/codex-acp`        | `codex-acp`        |

旧版の `@zed-industries` アダプターをインストールしている場合は、上記の対応するパッケージに置き換えてください。新旧で実行ファイル名が同じなので、`PATH` に旧版があれば `npx` より優先されます。リソースに旧パッケージ用のカスタムコマンドを設定している場合は、そのコマンドを更新するか、設定をクリアしてプリセットによる自動検出に戻してください。接続確認に表示される案内に沿ってサインインします。確認やサインインに時間がかかりすぎる場合は、**Cancel**、**Check again** の順に選び、CLI の現在の状態を確認してください。ターミナルでのサインインコマンドは Harness UI の Host 上で実行します。Windows では PowerShell を使います。アダプターのターミナルログインで追加の環境変数が必要な場合は、アダプター側のサインイン手順に従ってください。

現在の Claude Code アダプターは、Claude 自身のプロジェクト指示設定に従います。プロジェクトに `AGENTS.md` と `CLAUDE.md` の両方があり、Claude に両方を読み込ませる場合は、`CLAUDE.md` に `@AGENTS.md` を追加してください。

## 外部の ACP Agent のデフォルトを設定する

WebUI で **Settings → Agents** を開き、保存した ACP Agent を選びます。**Default options** の **Load options** を選んで候補を読み込みます。候補一覧の取得にはデフォルトプロジェクトのワークスペースを使います。Host レベルの接続確認でサインインを求められても、ワークスペース固有の認証情報を利用できる場合があります。モデルを変更すると、推論レベルなど、モデルに依存する候補が更新されます。個別の設定を解除するには **Agent default** を選び、変更を保存します。

`acp_agents/` 内のリソースで `default_options` を編集することもできます。Agent が返す ID と値を使って、たとえば次のように設定します。

```yaml
default_options:
  mode: plan
```

デフォルトは、WebUI とターミナルで開始する新規セッションの初期値になります。ワーカー用のセッションも対象です。チャットごとの選択が優先され、プロンプトを送信済みのチャットは保存された設定を保持します。Agent が設定済みのデフォルトを提供しなくなった場合、新規セッションではそのオプションに接続先の現在値を使います。

## 組み込みのサブエージェント

Harness UI には三つの組み込みサブエージェントがあり、**ルートの YAML**（`a13n-harness-ui.yaml`）で設定します。

| 名前            | 役割                                                     |
| --------------- | -------------------------------------------------------- |
| `explorer`      | 実装箇所を探し、参照先のファイルを報告します。           |
| `code-reviewer` | 変更をレビューし、重要な不具合を報告します。             |
| `executor`      | 期待する結果が明確で、範囲を限定したタスクを完遂します。 |

```yaml title="a13n-harness-ui.yaml"
subagents:
  include: [explorer, code-reviewer]
```

組み込みのサブエージェントは、親の Model、Capabilities、利用可能なツールを引き継ぎます。内容は `a13n-harness-ui config subagents` で確認できます。一つの Agent にだけ組み込みの役割を追加する場合は、その Agent の `subagents` リストに `- markdown: subagent-builtin-explorer` を追加します。

## 動的サブエージェントと結果の受け取り

`spawn_subagent` を有効にすると、ルートの会話から、現在の会話の Model を使ってタスク専用の末端サブエージェントを必要に応じて作成できます。

```yaml title="a13n-harness-ui.yaml"
subagents:
  dynamic:
    enabled: true
```

- 設定で宣言したサブエージェントも動的サブエージェントも、`agent_creation.allowed_models` が空の場合に、親が実際に使用している Model を利用できます。ほかの Model を選べるようにするには、`allowed_models` にその ID を追加します。`spawn_subagent` の `model` を省略した場合に別の Model を使うには、`agent_creation.default_model` にそれらの ID の一つを設定します。
- Model や Agent に適したタスクは、**When to use** に記述します。親は、動的サブエージェントの Model を選ぶときや、設定済みの Agent に作業を任せるときに、この記述を参照できます。
- 動的サブエージェントは親のツールと実行環境を引き継ぎ、会話履歴が空の状態で始まります。最終結果は親に自動で返されます。
- Agent は `subagent_info`、`wait_subagent`、`steer_subagent`、`resume_subagent` で、実行中の子を管理できます。

## Markdown でサブエージェントを書く

親の Model と Capabilities を共有しつつ、役割に特化した指示を与えたり、使えるツールを絞ったりする場合は、`subagents/` に Markdown ファイルを作成します。

```markdown title="subagents/investigator.md"
---
name: investigator
description: Trace a bounded repository question and report evidence.
instruction: Use for focused read-only discovery before implementation.
tools: [glob, grep, ls, view]
---

Find the relevant implementation and tests. Return exact file paths and explain
how the pieces connect. Do not modify files.
```

`agents/coder.yaml` で参照します。

```yaml
subagents:
  - markdown: subagent-investigator
```

## 既存の Agent をサブエージェントとして参照する

専用の Model、Capabilities、MCP サーバーが必要なサブエージェントは、通常の `agents/*.yaml` ファイルで定義し、ID で参照します。参照したサブエージェントの `name` と `instructions` には、その Agent ファイルの値が使われます。

```yaml title="agents/coder.yaml"
subagents:
  - agent: agent-specialist
```

## 指示とガイダンス

- **`instructions`：** Agent の YAML で定義します。
- **グローバルの `AGENTS.md`：** Harness UI の設定ディレクトリに置きます。ルートと子の両方の会話に指示として渡されます。
- **プロジェクトの `AGENTS.md`：** アクティブなワークスペースのルートから自動検出されます。

## ツール検索のグループ

大規模な MCP サーバーなど、Agent で利用できるツールが多い場合は、Agent に `tool_search` グループを設定します。Agent が検索した時点で該当ツールのスキーマを読み込むため、ツールの権限を変えずにプロンプトのトークン消費を抑えられます。

**ホストツール**で**ブラウザー**または**スケジュール**を選ぶと、ホストツールをグループ化できます。ホストドメインごとに専用グループを作成し、ほかのソースは追加しません。グループは、そのツールを利用できるルート実行にだけ表示されます。たとえば `tool_search.groups.web: {description: Browser automation, host: browser}` はブラウザーツールを `web` にまとめます。`tools` を明示する場合は `web__browser_observe` のような名前を指定します。

## Agent ファイルのリファレンス

| フィールド                       | デフォルト | 用途                                                                     |
| -------------------------------- | ---------- | ------------------------------------------------------------------------ |
| `id`, `name`                     | 必須       | `agent-` で始まる一意の ID と表示名                                      |
| `model`                          | 必須       | 保存済みの Model の ID                                                   |
| `instructions`                   | `""`       | Agent の役割を指定するプロンプト                                         |
| `capabilities`                   | `[]`       | 有効にする Capabilities（`dynamic_environment`、`web`、`skills` など）   |
| `tools`                          | `null`     | Agent に表示するツールを絞る、完全一致の許可リスト（任意）               |
| `subagents`                      | `[]`       | `markdown:` または `agent:` で指定する子エントリのリスト                 |
| `mcp_servers`, `harness_plugins` | `null`     | 選択した MCP サーバーの ID（`null` はデフォルトを継承）とプラグインの ID |
| `tool_search`                    | `null`     | ツールをグループ化して検索する設定（任意）                               |
