---
title: モデルプロバイダーリファレンス
description: Service で OpenAI、Anthropic、Gemini、Bedrock、Vertex AI、Azure、Codex、ChatGPT、カスタムゲートウェイに接続するための設定リファレンスです。
---

[モデルの利用手順](models.md)を選んだ後、プロバイダーごとの設定をこのリファレンスで確認します。

## モデルプロバイダー

1. **Models → Add model** を開きます。ワークスペースにプロバイダーがない場合は、接続フォームが直接開きます。既存のプロバイダーがある場合は、その中から選ぶか **Connect a new provider** を選択します。
2. プロバイダーの種類を選び、接続情報を入力します。API キーは専用の認証情報欄に入力してください。
3. プロバイダーを保存し、[モデルを追加する](models.md#add-a-model)手順に進みます。後からアカウントを管理するには、**Workspace settings → Providers** を開きます。

![Console のモデルプロバイダーカタログ](../../.github/assets/console-model-providers.webp)

モデルを呼び出すときに使える API は、プロバイダーの種類によって決まります。各行の先頭にある API がデフォルトです。

| プロバイダーの種類                                                 | モデル API                                                                                                                    |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------- |
| `openai`                                                           | `openai.responses`, `openai.chat_completions`, `openai.realtime`, `openai.live`, [`nexushub.live`](realtime.md#nexushub-live) |
| `azure_openai`                                                     | `openai.responses`, `openai.chat_completions`, `azure.realtime`                                                               |
| `anthropic`                                                        | `anthropic.messages`                                                                                                          |
| `google_gemini`                                                    | `google.generate_content`, `google.realtime`                                                                                  |
| `google_vertex`                                                    | `google.generate_content`                                                                                                     |
| `aws_bedrock`                                                      | `bedrock.converse`, `bedrock_mantle.responses`, `bedrock_mantle.chat_completions`                                             |
| `openrouter`                                                       | `openrouter.chat_completions`                                                                                                 |
| `fireworks`, `together`, `cerebras`, `sambanova`, `vercel`         | `openai.chat_completions`                                                                                                     |
| `xai`                                                              | `openai.chat_completions`, `xai.realtime`                                                                                     |
| `ollama`                                                           | `ollama.chat_completions`                                                                                                     |
| `alibaba_model_studio`, `deepseek`, `moonshot`, `minimax`, `zhipu` | `openai.chat_completions`                                                                                                     |
| `cloudflare_ai_gateway`                                            | `openai.chat_completions`                                                                                                     |
| `typesafe`                                                         | `typesafe.system_one`                                                                                                         |
| `openai_chatgpt`                                                   | `openai.responses`。認可手順は後述します。                                                                                    |

Realtime モデルは公式エンドポイントを使います。Azure OpenAI では、`resource_endpoint` に `*.openai.azure.com` のエンドポイントを指定します。エンドポイントとヘッダーの制約については、[Realtime API（Alpha）](realtime.md#choose-a-provider-and-transport)を参照してください。

API クライアントは `/api/v1/model-providers` でアカウントを作成します。デプロイで利用できる設定、認証情報、リクエスト設定のスキーマは `GET /api/v1/provider-types/model` で取得できます。API キーを使う種類の大半では `credential: {"api_key": "..."}` と、オプションの `config.base_url` を指定できます。認証情報の保存、テスト、ローテーションについては、[プロバイダーの操作](resources.md#providers)を参照してください。

以下の Chat Completions プロバイダーでは、提供元のモデル ID を省略せずに指定します。アカウントの都合で上書きが必要な場合を除き、デフォルトのエンドポイントを使います。

| プロバイダーの種類 | デフォルトのエンドポイント              | カタログのチャンネル |
| ------------------ | --------------------------------------- | -------------------- |
| `fireworks`        | `https://api.fireworks.ai/inference/v1` | `fireworks-ai`       |
| `together`         | `https://api.together.xyz/v1`           | `togetherai`         |
| `cerebras`         | `https://api.cerebras.ai/v1`            | `cerebras`           |
| `sambanova`        | `https://api.sambanova.ai/v1`           | `sambanova`          |
| `vercel`           | `https://ai-gateway.vercel.sh/v1`       | `vercel`             |
| `xai`              | `https://api.x.ai/v1`                   | `xai`, `x-ai`        |

たとえば、Fireworks では `accounts/fireworks/models/llama-v3p3-70b-instruct`、Together では `meta-llama/Llama-3.3-70B-Instruct-Turbo`、Vercel では `anthropic/claude-sonnet-4.6` のようなゲートウェイ ID を使います。自分のアカウントで利用できる ID を選んでください。これらは HTTP の Chat Completions 用エンドポイントです。この API では Responses や xAI ネイティブのサーバー側検索ツールは使えません。Grok Voice には `xai.realtime` を使います。Vercel 以外は接続だけをテストできます。Vercel の公開モデル一覧では認証情報を検証できないため、モデルにリクエストを送ってアクセスを確認してください。

**Google Vertex AI** では、アクセス方法に合った認証情報を使います。

- **API key:** API キーで接続するゲートウェイ、または Vertex Express Mode で使います。Project ID と Location は空欄にします。ゲートウェイの場合、Base URL には `/v1beta1` やモデルのパスを含めず、オリジンだけを入力します。SDK は `/v1beta1/publishers/google/models/...` に `x-goog-api-key` を送信します。
- **Service account:** フラットなサービスアカウントの認証情報オブジェクトを入力し、必須項目の Project ID と Location を指定します。認証情報の種類を切り替えると、それまでの入力内容はクリアされます。

**Cloudflare AI Gateway** では `account_id` に 32 文字の Cloudflare アカウント ID を設定し、その API トークンを `api_key` として保存します。トークンには **Account → Workers AI → Read** 権限が必要です。Cloudflare 側で、デフォルトエイリアス用の BYOK 認証情報または統合請求を設定します。ゲートウェイを選ぶには `gateway_id` を設定します。デフォルトのゲートウェイにあるサードパーティーモデルを使う場合は省略します。`openai/gpt-5.4` や `anthropic/claude-sonnet-4.6` のような完全な ID を使います。いずれも `openai.chat_completions` を使います。カスタムの `base_url` はアカウント情報から組み立てたエンドポイントを上書きします。末尾を `/ai` とし、`/v1`、メソッドのパス、クエリ、フラグメントは含めないでください。動作確認にはモデルへのリクエストを使います。この連携では接続だけのテスト、ネイティブのサーバーツール、Workers AI 専用のカタログは利用できません。[Cloudflare の統合 REST API](https://developers.cloudflare.com/ai-gateway/usage/rest-api/)を参照してください。

ヘッダーに基づいてルーティングや課金を行うゲートウェイでは、プロバイダーに **extra request headers** を最大 32 個追加できます。値は暗号化され、読み取り時に公開されるのは `header_names` だけです。プロバイダーに `PATCH` を送る場合、値を指定するとその名前のヘッダーが設定され、`null` で削除され、省略すると保持されます。トランスポート、認証、プロトコルに関わるヘッダー名は予約済みです。シークレットにはこの暗号化されるヘッダーを使います。[リクエスト単位のヘッダー](models.md#advanced-request-settings)は読み取り可能な設定です。

## ChatGPT サブスクリプションプロバイダー

`openai_chatgpt` を使うと、ワークスペース全体で ChatGPT プランを使えるように認可できます。認可情報はプロバイダーリソースに保存されます。

1. **Workspace settings → Providers** で **ChatGPT** プロバイダーを追加します。デフォルトのフローではパブリック OAuth クライアントを動的に登録するため、固定の認証情報は不要です。
2. **Continue with ChatGPT** を選び、認可リンクを開きます。この接続でモデルを呼び出せるように、サインイン時に ChatGPT プランの使用に同意します。
3. ブラウザーのアドレスバーからコールバック URL 全体をコピーして **Complete callback URL** に貼り付け、**Complete sign-in** を選びます。ループバックのページが開けない場合でも、URL はコピーしてください。この URL は第三者に共有しないでください。
4. `openai.responses` と、アカウントで使えるモデルのスラッグを指定してモデルを追加します。アカウントに表示される候補を選ぶか ID を手入力し、エージェントからテストメッセージを送信します。

Service はリモートでも実行できます。貼り付けられたコールバックを検証して認可コードを交換するため、その URL を取得したり、ブラウザーからサーバーのループバックリスナーにアクセスしたりする必要はありません。入力したコールバックが無効な場合は、修正して再試行できます。コード交換が始まった後にサインインが失敗した場合は、認可手順を最初からやり直します。

API で連携する場合は、次の順に操作します。

| 作業                         | `/api/v1/model-providers/{id}` 以下のリクエスト                               | 保存・確認する内容                                                                                             |
| ---------------------------- | ----------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| サインインを開始             | `POST /authorize` に `{}` を渡す                                              | `authorization_url` を開き、`attempt_id` を保存します。                                                        |
| サインインを完了             | `POST /authorization/callback` に `attempt_id` と完全な `callback_url` を渡す | 認可状態を確認します。                                                                                         |
| 状態を確認                   | `GET /authorization`                                                          | 認証情報を含まない状態とアカウントのメタデータを確認します。                                                   |
| アカウントのモデルを一覧表示 | `GET /models`                                                                 | アカウントに表示される `slug` と `display_name` を確認します。推論の利用可否はプランの権限によって決まります。 |
| 接続を解除                   | `DELETE /authorization`                                                       | ローカルのトークンが消去されます。リモート側のアクセスは ChatGPT の設定で管理します。                          |

再度サインインすると、登録時のメタデータが再利用されます。**Use another ChatGPT account** を選ぶか、`POST /authorize` に `{"new_registration": true}` を渡すと、保存済みのアカウントヒントを使わずに進めます。クライアントが未設定の場合は新しい動的登録を行い、明示的に設定したクライアントがあればその設定を維持します。Codex の認証情報でこの認可を代用することはできません。

このプロバイダーのエンドポイントは固定です。トークンと保留中の認可は、プロバイダーが管理する状態に暗号化して保存されます。リクエストは常に `store: false` を指定し、ストリーミングを使います。ストリーミングを指定していない呼び出し元には、ストリームをまとめた結果が返ります。Temperature、Top P、出力トークン数の上限は指定されません。その他の設定とツールは公式の ChatGPT プロファイルに従います。API キーで使うモデルの挙動がそのまま引き継がれるわけではありません。

### セルフホスト環境のコールバック

パブリッククライアントと `http://127.0.0.1:<port>/auth/callback` を使います。プロバイダーの編集画面にある **OAuth client ID** とループバックコールバックの設定は、デプロイのデフォルトより優先されます。空欄にするとデプロイの設定を引き継ぎます。サインインをやり直す前に変更を保存してください。

```sh
export A13N_PROVIDERS__CHATGPT_REDIRECT_URI="http://127.0.0.1:1456/auth/callback"
# Optional: reuse an issued public-client registration.
export A13N_PROVIDERS__CHATGPT_CLIENT_ID="issued-public-client"
```

コンフィデンシャルクライアントやホスト型の HTTPS コールバックから移行する場合は、古い認証情報を消去し、パブリッククライアントを使ったループバックフローを設定してから再認可します。クライアントシークレットと従来のホスト型コールバックルートには対応していません。既存のパブリッククライアントのトークンは引き続き読み取れます。アップグレード後は、途中だったサインインをやり直してください。クライアント ID を変更すると、別のクライアントが保存したアカウントヒントを使わずに済みます。

有効期限切れや 401 応答時のトークン更新は、公式プロバイダーが処理します。Service は認証情報を一式置き換えて保存し、接続解除や置き換えの後に届いた古い状態の保存は拒否します。複数の Worker が同じリフレッシュトークンを同時に使おうとして競合することはあります。サブスクリプションを並行して使う場合は、更新の失敗を監視し、必要に応じて再認可してください。稼働中のプロバイダーには、ローカルでの接続解除後もキャッシュ済みトークンが残ることがあります。推論、トークン更新、モデルの検出には Service のモデル通信の上限が適用され、認可コードの交換には固定のエンドポイントを使う公式クライアントが使われます。共通の連携については、[モデル認証](../a13n-harness/model-authentication.md)を参照してください。

## Google AI Plan サブスクリプションプロバイダー

Google の [Ultra パイロット](https://aistudio.google.com/docs/google-ai-plan-in-other-apps)は、[対象の 7 アプリ](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)向けに 2027 年 1 月 9 日まで実施されます。Agent Foundation は対象に含まれていません。デプロイとワークスペースでの利用目的について Google の承認を受けていない限り、Gemini API キーを使ってください。Google の FAQ では、一覧にないアプリ、非公式プラグイン、プロキシは対象外です。[パイロットの利用条件、割り当て、リファレンス実装](../a13n-harness/model-authentication.md#google-ai-plan-subscription)を参照してください。

承認を受けた連携では、`google_ai_plan` のモデルプロバイダーを作成します。アプリの登録情報を **Google OAuth client** に入力します。デプロイのクライアント ID とシークレットを使う場合は、両方のフィールドを空欄にします。プロバイダーの認証情報は暗号化され、`providers.google_ai_plan_client_id` と `providers.google_ai_plan_client_secret`（または `A13N_GOOGLE_AI_PLAN_CLIENT_ID` と `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`）より優先されます。保存後、対象となる個人の Ultra アカウントでサインインし、ループバック URL 全体を貼り付けます。ID とシークレットの組を置き換えるか消去すると、認可が解除されます。Google は 7 日ごとに再接続を求めます。トークン更新時に `invalid_grant` または `invalid_dpop_proof` が返った場合も、再接続が必要です。

**Request headers** を開き、**User-Agent**（`config.user_agent`）や追加ヘッダー（`extra_headers`）を設定します。ユーザーエージェントが未設定の場合は `A13N_GOOGLE_AI_PLAN_USER_AGENT`、それも未設定の場合は `agent-foundation/<version>` が使われます。Service は追加ヘッダーの値をプロバイダーごとに暗号化します。これらの設定は `google.interactions` にのみ適用され、モデルのデフォルト設定や個々のリクエストで上書きできません。

対象のアプリとモデルはすべて、Antigravity とは別の月間利用枠を共有します。[Unpaid Services の利用規約](https://aistudio.google.com/docs/terms#unpaid-services)が適用されます。Google はプロンプト、コードのコンテキスト、ツール呼び出し、レスポンスを記録し、製品やモデルの改善に使うことがあります。機密性のあるコードや規制対象のコードには、この接続経路を使わないでください。Google Search によるグラウンディングには、別途 API キーを設定する必要があります。Service が有料の推論に自動で切り替えることはありません。
