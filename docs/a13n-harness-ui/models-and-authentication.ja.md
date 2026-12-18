---
title: Model と認証
description: Harness UI で API キーと OAuth サブスクリプション（Codex、ChatGPT、Grok、GitHub Copilot）を設定し、推論の強度とコンテキストウィンドウを調整します。
---

**Model** はリクエスト設定を含む、再利用可能なプロバイダー接続です（`models/*.yaml`）。**Agent** は ID で Model を選び、指示とツールを組み合わせます。認証情報は YAML と分けて保存します。

## Model を作成・管理する

WebUI の **Settings → Models** または CLI から Model を追加します。

```console
a13n-harness-ui add model
```

1. API のプロバイダーやプロトコル、またはサブスクリプション（ChatGPT、Codex、Grok、GitHub Copilot）を選びます。
2. 保存済みキーの選択、新しいキーの入力、環境変数の参照、サブスクリプションのアカウントグループの選択のいずれかで、認証情報を設定します。
3. 推奨モデルを選ぶか、プロバイダーのモデル ID を入力します。デフォルトの設定（推論、速度ティア、コンテキスト予算）を確認して保存します。
4. 会話で Model を選び（TUI では `/model`、WebUI では入力欄の下部）、短いプロンプトを送って接続を確認します。

WebUI で Model を開き、**Model defaults → Context** を選ぶと、**Context budget**（Harness がコンテキスト管理に使うトークン予算）、**Auto-compaction threshold**（自動圧縮のしきい値、デフォルトは 90%）、**Context reminder threshold**（通知のしきい値、デフォルトは 65%）を設定できます。しきい値を空にするとデフォルトに戻ります。コンテキストウィンドウが判明していれば、設定画面におおよそのトークン数が表示されます。

TUI では次のコマンドを使います。

| コマンド                               | 動作                                                  |
| -------------------------------------- | ----------------------------------------------------- |
| `/agent` または `/agent agent-primary` | Agent の設定一式を選択します                          |
| `/model` または `/model model-primary` | Model を上書きし、この Project の選択として記憶します |
| `/model default`                       | Model の上書きと、Project に記憶した選択を解除します  |
| `/thinking` / `/thinking default`      | 次の Run の推論の強度を確認・リセットします           |
| `/status`                              | 現在の Agent、Model、使用量を確認します               |

## Codex の Model 設定例

1. `a13n-harness-ui login codex` でサインインします。
2. ルート設定と同じディレクトリに `models/codex.yaml` を保存します（`a13n-harness-ui config path` で場所を確認できます）。

```yaml title="models/codex.yaml"
schema_version: "1"
kind: model
id: model-codex
name: Codex
route: openai-codex:gpt-6.2-sol
authentication:
  kind: codex_subscription
settings:
  openai_reasoning_effort: high
  openai_reasoning_summary: detailed
  openai_store: false
model_characteristics:
  context_window_tokens: 350000
  proactive_context_management_threshold: 0.65
  compact_threshold: 0.90
```

3. `a13n-harness-ui config validate` を実行し、`/model model-codex` で選んでプロンプトを試します。

Codex サブスクリプションの Model は、プロバイダーのデフォルトの推論モードに従います。Harness UI は **Reasoning mode** を表示せず、送信時や再試行時に以前の Pro や Standard の選択を適用しません。推論の強度と速度は引き続き調整できます。対応する OpenAI Responses API の Model では推論モードを明示的に選べます。

## Model ファイルのリファレンス

すべての Model ファイルに `schema_version: "1"`、`kind: model`、`model-` で始まる一意の ID、`name` が必要です。

| フィールド              | デフォルト | 用途                                                             |
| ----------------------- | ---------- | ---------------------------------------------------------------- |
| `route`                 | 必須       | プロバイダーとモデル ID（例：`openai-responses:gpt-5`）          |
| `authentication`        | 必須       | ルートに対応する認証情報の取得元                                 |
| `settings`              | `{}`       | リクエストパラメーター（推論、`max_tokens`、`temperature` など） |
| `model_configuration`   | `{}`       | 接続設定（`base_url`、`session_affinity_header`）                |
| `model_characteristics` | `null`     | ローカルのコンテキスト予算、圧縮のしきい値、メディアポリシー     |

API キー認証には環境変数か、保存済みのキー（`a13n-harness-ui auth key set key-primary`）を使います。

```yaml
authentication:
  kind: api_key
  env: OPENAI_API_KEY # or credential_ref: key-primary
```

サブスクリプション認証には `chatgpt_subscription`、`codex_subscription`、`grok_subscription`、`copilot_subscription` のいずれかを使います。Codex と Grok では任意で `group` を指定できます。

### コンテキストとモダリティの設定

ローカルの予算と対応メディアは `model_characteristics` 以下で設定します。

| フィールド                               | デフォルト | 意味                                                                                                              |
| ---------------------------------------- | ---------- | ----------------------------------------------------------------------------------------------------------------- |
| `context_window_tokens`                  | `null`     | ローカルで使うコンテキスト予算                                                                                    |
| `proactive_context_management_threshold` | `0.65`     | ツールの結果が返った後に通知するコンテキストの使用割合。`null` で通知を無効にします                               |
| `compact_threshold`                      | `0.90`     | 圧縮を開始する使用割合                                                                                            |
| `capabilities`                           | `[]`       | バイナリの入力形式：`image_understanding`、`audio_understanding`、`video_understanding`、`document_understanding` |
| `image_input`                            | 既定の制限 | 画像の制限（`max_images`、`image_retention_ratio`、`max_image_bytes`、`support_gif`）。`null` で無効にします      |
| `video_input.max_video_bytes`            | `10485760` | 動画 1 件あたり、およびリクエストあたりの base64 エンコード後の予算                                               |
| `audio_input.max_audio_bytes`            | `10485760` | 音声ファイル 1 件あたり、およびリクエストあたりの base64 エンコード後の予算                                       |

## ネイティブリクエストと接続の設定

**Settings → Models → Prompt caching** でインスタンスのデフォルトを設定し、Anthropic と OpenAI の保持期間を個別に選べます。インスタンスの設定を引き継ぐには **Follow default**、そのプロバイダーにデフォルトを付加しないようにするには **Off** を選びます。同等の `a13n-harness-ui.yaml` 設定は次のとおりです。

```yaml
auto_prompt_cache:
  anthropic: 5m
  openai: 12h
```

初期設定は **Provider default**（`true`）です。すべてのモデルでデフォルトの付加を止めるには `auto_prompt_cache: false` を設定してください。Anthropic の設定は Anthropic Messages と OpenRouter の Claude ルートに、OpenAI の設定は OpenAI Responses と Chat Completions の API に適用されます。指定できる保持期間はモデルと API によって異なります。

インスタンスのポリシーを上書きするには、モデルの **Model defaults → Prompt caching** を開きます。**Automatic** はインスタンスのポリシーを継承し、**Disabled** は `cache: false` を設定します。指定できる保持期間はルートによって異なります。YAML に対象外のポリシーがある場合、エディターは **Custom** と表示します。別のモードを選んだときに置き換わるのは、そのモデルのキャッシュ設定だけです。Anthropic のブロック単位のキャッシュでは、明示的に指定したブロックの値が優先されます。プロバイダーアダプターは、先行するブレークポイントの保持期間を後続のものに合わせて延ばす場合があります。

プロバイダーのパラメーター（`max_tokens`、`temperature`、`thinking`、`openai_reasoning_effort`、`anthropic_thinking`、`google_thinking_config`、`service_tier`、`openai_transport: websocket|http`、`extra_headers`、`extra_body`）は `settings` で指定します。

OpenAI または Codex 接続のモデルでは、**Model defaults → Service speed** から **Provider default**（`openai_service_tier` と `service_tier` を省略）、**Standard**（`openai_service_tier: default`）、**Fast - priority usage**（`openai_service_tier: priority`）を選べます。Codex サブスクリプションのリクエストでは、最上位の `auto` はプロバイダーのデフォルトとして省略します。`default`、`priority` などの明示的なティア、および `extra_body.service_tier` の直接指定は保持します。

カスタムの HTTP/API キー用エンドポイントやゲートウェイには `model_configuration.base_url` を使います（例：`route: google-cloud:<model-id>` と `base_url: https://gateway.example.com`）。サブスクリプションのルートとネイティブの `xai:` gRPC ではカスタムの `base_url` は指定できません。

## サブスクリプションへのログインと API キー

| プロバイダー   | ログインコマンド                        | 備考                                                              |
| -------------- | --------------------------------------- | ----------------------------------------------------------------- |
| API キー       | `a13n-harness-ui auth key set <key-id>` | ローカルのキーストアに保存し、`credential_ref` で参照します       |
| Codex / Grok   | `a13n-harness-ui login codex` / `grok`  | ブラウザーでの OAuth 認証。名前付きアカウントグループに対応します |
| ChatGPT        | `a13n-harness-ui login chatgpt`         | OAuth コールバック URL を貼り付ける方式です                       |
| GitHub Copilot | `a13n-harness-ui login copilot`         | 公開された Copilot App ID を用いるデバイス認可フローです          |

Codex で認可が拒否された場合は、**Settings → Accounts → Subscription accounts** の **Sign in again** を選びます。使用量の更新だけに失敗した場合は **Retry refresh** を選んでください。保存されている利用枠を最後に取得した時刻はカードに表示されます。

Harness UI はリクエストを振り分ける際に、再認証が必要なアカウントをスキップします。CLI からインポートしたログインの場合、ここでサインインすると Harness UI 専用のセッションが作成され、CLI のログインには影響しません。

### GitHub Copilot サブスクリプション

`a13n-harness-ui login copilot` を実行し、表示された GitHub の確認 URL を開いてデバイスコードを入力します。独自の OAuth App を登録する必要はありません。`route: github-copilot:<model-id>` と `authentication: {kind: copilot_subscription}` を指定します。

### Google AI Plan サブスクリプション

Google は 2027 年 1 月 9 日まで [Ultra のパイロット](https://aistudio.google.com/docs/google-ai-plan-in-other-apps)を掲載アプリに限定しています（[告知](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)）。Agent Foundation は掲載対象外です。独自のアプリについて Google の承認を受けずに Gemini を利用するには、Gemini API キーを設定してください。[パイロットの対象条件、利用枠、参考実装](../a13n-harness/model-authentication.md#google-ai-plan-subscription)を参照してください。

承認済みの連携では、**Settings → Accounts & keys → Subscription accounts** を開きます。Google AI Plan のアカウントを開き、**Configure** を選んでアプリに承認された OAuth クライアント ID とシークレットを保存します。次に **Connect account** を選び、対象となる個人の Ultra 加入者としてサインインします。リモートのホストでは手動コールバックを使い、ブラウザーのループバック URL を省略せずに貼り付けます。**Clear saved client** はデプロイメントの値の組（`A13N_GOOGLE_AI_PLAN_CLIENT_ID` と `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`）に戻します。7 日ごと、または Google が `invalid_grant` や `invalid_dpop_proof` でグラントを拒否した場合に接続し直してください。

必要に応じて **Configure → Request headers** で `User-Agent` を設定するか、個々のヘッダーを追加・編集・削除します。既存のヘッダーの値を保持するには、その入力欄を空欄にしてください。デプロイメントのデフォルトに戻すには **Reset headers**、**Save** の順に選びます。保存した値はホストの非公開ストアに保持され、画面には表示されません。ヘッダーを変更してもサインインは維持されます。

月間の利用枠は対象のアプリとモデルで共有し、Antigravity の利用枠とは別です。Google の[無償サービスに関する規約](https://aistudio.google.com/docs/terms#unpaid-services)が適用され、プロンプト、コードのコンテキスト、ツールの呼び出し、応答が記録され、製品やモデルの改善に利用される場合があります。機密コードや規制対象のコードは送らないでください。有料の Gemini API キーに自動で切り替わることはありません。

### アカウントの保存場所

認証情報とサブスクリプショングループ（`subscription_groups/*.yaml`）は Harness UI の状態ディレクトリ（デフォルトは `~/.a13n-harness-ui/`）以下に保存され、ファイルのアクセス権は所有者のみに限定されます。API キーや OAuth トークンの値を YAML ファイルに直接書かないでください。

### メディア理解のデフォルト

現在の Model が画像、音声、動画を直接読み取れない場合に備えて、代替の Model ID を **Settings → Models** または TUI の `/model defaults` で選択します。`a13n-harness-ui.yaml` で設定する場合は `media_understanding.image`、`.audio`、`.video` を指定します。
