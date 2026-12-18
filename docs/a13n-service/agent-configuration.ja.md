---
title: エージェントを設定する
description: Service で不変のエージェントリビジョンを管理し、ツール権限と LLM によるリスク審査、サブエージェント、コンテキスト圧縮、プラグインを設定します。
---

Console または [Agent Composer](agent-composer.md) でエージェントのドラフトに機能を設定します。設定を検証し、番号付きのリビジョンを公開したら（`POST /api/v1/agents/{agent_id}/revisions`）、テストしてからデフォルトに切り替えます。

## エージェント設定

<span id="configuration-fields"></span>

| 機能                                     | エージェントの `config` フィールド                                                          | ガイド                                                       |
| ---------------------------------------- | ------------------------------------------------------------------------------------------- | ------------------------------------------------------------ |
| モデルと指示                             | `model`、`instructions`、`model_settings`、`model_characteristics`                          | [モデル](models.md)                                          |
| ツールと接続                             | `toolsets`、`connection_tools`、`tool_search`                                               | [ツールと接続](tools.md)                                     |
| スキル                                   | `skills: [{skill_id, revision_id}]`                                                         | [スキル](skills.md)                                          |
| クライアントツールと質問                 | `client_tools`、`user_questions`                                                            | [クライアントツールと質問](#client-tools-and-questions)      |
| 委任                                     | `subagents`                                                                                 | [サブエージェント](#subagents)                               |
| リスク審査とメディア処理のフォールバック | `reviewer`、`media_understanding`                                                           | [メディア理解](models.md#media-understanding)                |
| 出力仕様と再試行                         | `output_spec`（JSON Schema、`variants`、または `alternatives`）、`retries: {tools, output}` | [実行オプション](execution-options.md)                       |
| デフォルトの実行環境                     | `default_environment_template_id` または `default_environment_id`、`lazy_environment`       | [実行環境](environments.md)                                  |
| メモリと圧縮                             | `memory`、`memory_mounts`、`background_compaction`                                          | [メモリ](memory.md)、[コンテキスト圧縮](#context-compaction) |
| ランタイムプラグイン                     | `plugins`                                                                                   | [プラグインの設定](#configure-plugins-in-console)            |

音声エージェントのメインモデルには、[リアルタイムモデル](realtime.md)を使います。サブエージェント、`reviewer`、`media_understanding` には、非リアルタイムモデルを選びます。通話中にバックグラウンドで進められる作業には、テキストモデルを使う `async` のサブエージェントを利用します。動的な起動を有効にする場合、`subagents.dynamic.default_model` には `allowed_models` に含まれる非リアルタイムモデルのキーを設定します。

## ツールの権限

<span id="set-approvals-and-automatic-review"></span>

`toolsets.<toolset>.tools.<tool>.permission` と `connection_tools[].permission` には、`allow`、`ask`、`review`、`deny`、`inherit` のいずれかを設定します。接続では `permissions` を使ってツール単位で上書きできます。

- **`ask`:** 実行を一時停止し、`waiting` 状態にします（`pending.approvals`）。
- **`review`:** 設定済みの `reviewer` モデルでリスクを評価し（`low`..`extra_high`）、設定したしきい値ポリシーに従って拒否するか、人の判断を求めます。デフォルトでは `extra_high` を拒否し、審査エラー時は人の判断を求めます。

エージェント設定の JSON で `respect_mcp_annotations: true` を設定すると、権限が `inherit` のツールに MCP サーバーのヒントが適用されます。`readOnlyHint: true` のツールは承認なしで実行されます。それ以外で `destructiveHint: true` のツールは承認を求めます。どちらのヒントもないツールは、提供元のデフォルト設定を使います。このオプションのデフォルトは `false` です。明示的に設定した権限は常に優先されます。

## クライアントツールと質問

アプリケーション側で実行するツールは `client_tools` で宣言します。`ask_user_question` を使うには `user_questions: true` を設定します。

```json
{
  "user_questions": true,
  "client_tools": [{
    "name": "open_ticket",
    "description": "Open a support ticket in the customer's CRM.",
    "parameters_json_schema": {
      "type": "object",
      "properties": {"title": {"type": "string"}},
      "required": ["title"]
    }
  }]
}
```

どちらも `pending.calls` で実行が一時停止します。アプリでツールを実行するか質問に回答し、[待機中の実行を再開](agents-and-runs.md#resume-a-waiting-run)します。

`async_user_questions: true` を設定すると、`ask_user_question_async` が使えるようになります。実行が進行している間も、Console は未回答の質問を入力欄の上に表示します。アプリケーション側のツールを非同期にするには、該当する `client_tools` の項目に `"mode": "async"` を設定します。結果は[ツール実行の応答エンドポイント](execution-options.md#retained-tool-executions)へ送信します。どちらの機能も明示的な有効化が必要です。クライアントツールのデフォルトモードと、終了時の `output.kind: "client_tool"` はいずれもブロッキングです。

## サブエージェント

ワークスペース内のエージェントを、`async` または `inline` のサブエージェントとして追加できます。デフォルトの `async` は、[非同期委任ツール](../a13n-harness/delegation-and-codeact.md#asynchronous-children)を使って同じセッション内に子スレッドを作成します。必要に応じて、その場でサブエージェントを起動する `spawn_subagent` も有効にできます。

```json
{
  "subagents": {
    "mode": "async",
    "named": {
      "researcher": {
        "agent_id": "ap_...",
        "description": "Finds and summarizes sources.",
        "usage_limits": {"request_limit": 20},
        "environment": {"mode": "shared"}
      }
    },
    "dynamic": {"enabled": true}
  }
}
```

非同期の委任では、`environment.mode` に `"shared"`、`"dedicated"`（`template_id` も指定）、`"none"` のいずれかを設定します。

## コンテキスト圧縮

デフォルトでは、同期圧縮とコンテキスト上限超過時の自動復旧が有効です。実行を止めずにバックグラウンドで要約を行うには、**Advanced → Context compaction** で有効にします。

```json
{"background_compaction": {"enabled": true, "blocking_threshold": 0.95}}
```

## Console でプラグインを設定する

**Capabilities → Plugins → Add plugin** で、運用者が `plugins.keys` で有効にしたプラグインファクトリーを選択します（`GET /api/v1/plugins`）。インスタンスに一意の名前を付け、必要な設定を入力して、リビジョンを保存します。

## ツール間でメディアを再利用する

スレッド専用の非公開オブジェクトライブラリ（`{"toolsets": {"object_store": {"enabled": true}}}`）を有効にすると、スクリーンショットやツールのバイナリ出力に `a13n-object://obj_...` 形式の参照が付きます（`asset_ref`、`asset_store`、`asset_list`、`asset_info`、`asset_delete`）。[Object Reference Transport](../a13n-harness/capabilities.md#object-reference-transport) を通じて、`config.object_ref_tools` で対象に指定した Base64 対応の MCP ツールへ参照を直接渡せます。Base64 データをモデルのトークン経由でやり取りする必要はありません。
