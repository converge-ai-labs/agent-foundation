---
title: モデル
description: Service で LLM プロバイダーに接続し、ワークスペースのモデルを登録します。推論とコンテキストのデフォルト設定、トークンのカスタム単価、メディア分析の設定方法を説明します。
---

まず提供元の認証情報を使って[モデルプロバイダーに接続](model-providers.md#model-providers)し、ワークスペースに**モデル**を登録します。エージェントは、変更できない `key` でモデルを参照します。

## モデルを追加する

Console で **Models → Add model** を開きます。プロバイダーを選び、カタログからモデルを選択するか、提供元のモデル ID を手動で入力します。機能、設定、料金を確認して保存します。

API を使う場合は `POST /api/v1/models` を呼び出します。ワークスペースとプロバイダーの両方に `write` 権限が必要です。

```json
{
  "provider_id": "mprov_...",
  "key": "local-llama",
  "name": "Llama (local)",
  "config": {
    "model_name": "llama3.3",
    "model_api": "ollama.chat_completions",
    "characteristics": {"context_window_tokens": 131072},
    "settings": {"max_tokens": 4096}
  }
}
```

- `GET /api/v1/model-catalog?provider=openai&model=gpt-5.5` から公開メタデータを取得すると、`characteristics`、`pricing`、`catalog_ref` を事前に埋められます。
- モデルを更新するには、`If-Match` を付けて `PATCH /api/v1/models/{key}` を呼び出します。`config` はオブジェクト全体を置き換えます。モデルを無効化するには `{"enabled": false}` を送ります。
- バイナリ入力のネイティブ対応（`image_understanding`、`video_understanding`、`audio_understanding`、`document_understanding`）は `config.characteristics` で宣言します。必要に応じて、同じ場所で `image_input` の制限（[共通の画像入力ポリシー](../a13n-harness/models.md#image-input-policy)）も設定できます。

音声に対応するには、モデル登録時に[リアルタイムモデル API](model-providers.md#model-providers)を選び、[リアルタイム通話](realtime.md)で使うエージェントのメインモデルに設定します。通常のテキスト実行には、非リアルタイムモデルを使います。リアルタイムの画像入力に対応しているかは、可用性を確認するレスポンスで確認できます。この情報はリアルタイムモデルのプロファイルに基づきます。

### リクエストの詳細設定

モデル全体のデフォルト値は `config.settings` に、エージェント単位の上書きは `agent.config.model_settings` に設定します。設定例には `openai_reasoning_effort`、`max_tokens`、`temperature`、`cache: "12h"`、`openai_store: false`、`extra_headers`、`extra_body` があります。

適用順序は「Service の基本設定 → モデルの `config.settings` → エージェントの `model_settings`」です。実行ごとに `model_settings` を指定すると、エージェントの `model_settings` オブジェクト全体が置き換わり、モデルのデフォルト値を基に適用されます。

Service は、プロンプトキャッシュをサポートするリクエスト型モデルで、この機能をデフォルトで自動的に有効にします。Anthropic と OpenAI の保持期間を個別に設定するには、Service の TOML に次の設定を追加します。

```toml
[providers.auto_prompt_cache]
anthropic = "5m"
openai = "12h"
```

同じポリシーは `A13N_PROVIDERS__AUTO_PROMPT_CACHE='{"anthropic":"5m","openai":"12h"}'` でも指定できます。Anthropic の設定は Anthropic Messages に加え、OpenRouter と Bedrock 経由の Anthropic 提供モデルに適用されます。OpenAI の設定は Responses と Chat Completions に適用され、これらの API を使う Azure モデルも対象です。個別設定を省略すると `default` に従います（`default` も省略した場合は `true`）。Service 全体でデフォルト値の自動追加を止めるには、`[providers]` に `auto_prompt_cache = false` を設定します。モデルとエージェントで明示した設定は引き続き適用されます。設定できる値は[設定リファレンス](configuration-reference.md#providers)を参照してください。

対応する非リアルタイムゲートウェイ経由でプロンプトキャッシュ用のルーティングを行うには、モデルプロバイダーに `config.session_affinity_header` を設定します。

## メディア理解

実行中のエージェントのメインモデルが画像、音声、動画のいずれかをネイティブに読み取れない場合に備え、ワークスペースで非リアルタイムのフォールバックモデルを設定できます。設定には **Workspace settings → Media understanding** を使うか、API で `GET` + `PUT /api/v1/media-understanding-defaults` を使います。更新時は `If-Match` と `{"image": "model-key", "video": null, "audio": null}` のような設定を渡します。エージェントに `media_understanding` を明示すると、ワークスペースのデフォルト設定より優先されます。

## 使用量と料金

Service は、コンテキスト圧縮、ツールのリスク審査、メディア理解、サブエージェントを含むすべての呼び出しを、選択されたワークスペースのモデル `key` に紐づけます。そのモデルに保存されている `pricing` を、呼び出し時点の値として[使用量レコード](inspect-runs.md#usage)に記録します。

## モデルプロバイダー

<span id="chatgpt-subscription-provider"></span> <span id="self-hosted-callback"></span>

- [モデルプロバイダーのリファレンス](model-providers.md)
