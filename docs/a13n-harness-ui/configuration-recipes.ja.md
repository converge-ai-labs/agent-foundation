---
title: よく使う設定レシピ
sidebarTitle: よく使う設定
description: Harness UI でよく使う YAML の例です。デフォルトの Agent、推論とコンテキストの予算、カスタムゲートウェイ、サブエージェント、シェルレビュー、MCP、スキルを設定できます。
---

まず `a13n-harness-ui config path` で設定ルート（デフォルトは `~/.a13n-harness-ui/a13n-harness-ui.yaml`）を確認します。設定ルートのディレクトリを基準に以下のレシピを適用し、`a13n-harness-ui config validate` で検証してください。

## デフォルトの Agent・Model・コンテキスト予算を変更する

新しい会話で使うデフォルトの Agent を `a13n-harness-ui.yaml` に設定し（`defaults: {agent: agent-coder}`）、API キー（`a13n-harness-ui auth key set key-primary`）と `models/` 以下の Model ファイルを保存します。

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  credential_ref: key-primary # or env: OPENAI_API_KEY
settings:
  thinking: high
model_characteristics:
  context_window_tokens: 128000
  proactive_context_management_threshold: 0.65
  compact_threshold: 0.90
```

Agent の YAML（`agents/coder.yaml`）に `model: model-primary` を指定します。Project に別の Model が保存されていた場合は、TUI の `/model default` でその上書きを解除します。

## OpenAI 互換ゲートウェイに接続する

`openai-chat:` を使い（ゲートウェイが対応していれば `openai-responses:` も可）、`model_configuration.base_url` にエンドポイントの URL を指定します。

```yaml title="models/compatible.yaml"
schema_version: "1"
kind: model
id: model-compatible
name: Compatible API
route: openai-chat:your-model-id
authentication:
  kind: api_key
  credential_ref: key-compatible
model_configuration:
  base_url: https://api.example.com/v1
settings: {}
```

## シェルレビューを設定する

ルートと子の Run で行われる `environment.shell_exec` の呼び出しを、実行前にレビュー用の Model または TypeSafe Jev に評価させることができます。[シェルレビューのショートカット](configuration.md#shell-review-shortcut)も参照してください。

```yaml title="a13n-harness-ui.yaml — merge into security"
security:
  shell_review:
    enable: true
    risk_threshold: extra_high
    model: model-review
    on_flagged: approval_required
    on_error: allow
```

TypeSafe Jev を `model-review` として使うには、`route: typesafe:jev-latest` と `authentication: {kind: api_key, env: TYPESAFE_API_KEY}` を指定した Model を保存します。

## MCP ツールのアノテーションを承認に使う

MCP サーバーが破壊的とマークしたツールを実行する前に確認を求めるには、Agent に権限の Capability を追加します。すでに `ToolPermissionsCapability` がある場合は、その設定に項目を追加してください。

```yaml
capabilities:
  - capability: ToolPermissionsCapability
    configuration:
      respect_mcp_annotations: true
```

既定値は `false` です。有効にすると、継承された権限では `readOnlyHint: true` のツールを許可し、`destructiveHint: true` で読み取り専用の指定がないツールには事前確認を求めます。その他のツールは提供元のデフォルトに従います。サーバーのアノテーションはヒントなので、ポリシーを確実に適用するには明示的なルールを設定してください。

## 組み込みサブエージェント・MCP サーバー・スキルを有効にする

- **組み込みサブエージェント（`explorer`、`code-reviewer`、`executor`）：** `a13n-harness-ui.yaml` に `subagents: {include: [explorer, code-reviewer]}` を追加します。`[]` を指定すると自動追加を無効にできます。`a13n-harness-ui config subagents --format json` で設定を確認します。
- **Agent で使う MCP サーバーとスキル：** `mcp/docs.yaml` を登録し（[MCP ガイド](mcp.md)）、Agent の YAML に `mcp_servers` と `skills` を追加します。`SKILL.md` は `.agents/skills/<name>/` 以下に置いてください。[スキル](skills-and-content-plugins.md)も参照してください。

```yaml title="agents/coder.yaml — merge into existing Agent"
mcp_servers: [mcp-docs]
capabilities:
  - capability: dynamic_environment
    configuration: {files_enabled: true, shell_enabled: true}
  - capability: skills
    configuration: {}
```

## 表示・ツールのタイムアウト・複数ルートの Project を調整する

```yaml title="a13n-harness-ui.yaml — merge into display and tools"
display:
  theme: dark
  mode: detailed
  show_status: true
  max_tool_result_lines: 15
  max_tool_argument_chars: 8192
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  interaction_timeout_seconds: 300
  enable_codeact: true
```

複数のリポジトリを扱うワークスペースでは、`projects/*.yaml` でルートを順に指定します（[Project](environments-and-projects.md#project-file-reference)）。編集が反映されない場合は、`config path` と `config validate` を実行します。無効な編集があった場合も最後に受理された設定が有効なので、データディレクトリは削除しないでください。`/status` で上書きの有無を確認し、新しい Run を開始します。
