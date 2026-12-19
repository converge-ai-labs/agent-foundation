---
title: モデルの認証と HTTP クライアント
sidebarTitle: 認証と HTTP クライアント
description: Codex、ChatGPT、Grok、GitHub Copilot のサブスクリプション向け OAuth を組み込み、認証情報の更新と独自の HTTP クライアントのライフサイクルを管理します。
---

独自のホストに、サブスクリプションの OAuth ログインやモデル用の独自 HTTP クライアントを組み込む場合に参照してください。ローカル CLI や WebUI の組み込みログインについては、[Harness UI のモデルと認証](../a13n-harness-ui/models-and-authentication.md)を参照してください。

アクセストークン、更新トークン、ID トークンはホストが所有するストレージに保管し、`AgentSpec`、`HarnessState`、トレース属性には含めないでください。認証済みのモデルは[実行時リゾルバー](models.md#model-selection)から返します。

## Codex の OAuth と `CodexRequestModel`

`CodexLoginFlow`（ローカルコールバック）または `CodexDeviceAuthorizationFlow`（ヘッドレスのデバイスコード）を使い、`OpenAICodexCredentialSource` を指定して `CodexRequestModel` を構築します。

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.models.codex import CodexRequestModel
from a13n_harness.providers.model.oauth import CodexDeviceAuthorizationFlow


async def device_login(show_device_code, publish_login):
    auth = await CodexDeviceAuthorizationFlow.start()
    await show_device_code(auth.verification_uri, auth.user_code)
    await publish_login(await auth.wait_for_login())


async def run_codex(prompt: str, *, model_name: str, source) -> str:
    async def resolve(context, model_id):
        return CodexRequestModel(
            model_name,
            credential_source=source,
            thread_id=context.deps.thread_id,
        )

    executable = HarnessBuilder().build(AgentSpec(model="logical:codex"), output_type=str)
    result = await executable.run(prompt, bindings=RunBindings.embedded(model_resolver=resolve))
    return result.output_or_raise()
```

`thread_id` はそのまま渡します。Harness が [UUID v5 のセッションアフィニティ](models.md#model-request-affinity)を自動で導出します。モデル設定で `openai_transport="websocket"` を指定すると、HTTP へのフォールバックを備えた Responses WebSocket トランスポートを利用できます。

## Grok、GitHub Copilot、ChatGPT のサブスクリプション

- **Grok（`a13n_harness.providers.model.oauth`）:** `GrokOAuthFlow.discover(...)` または `GrokDeviceAuthorizationFlow.start(...)` で認証します。`load` / `save` を備えたストアを `ProcessGrokCredentialSource(store)` でラップするか、プロセス間でアトミックな `load` / `rotate` を実装し、`build_grok_model(model_name, credential_source=source)` でモデルを構築します。
- **GitHub Copilot:** `GitHubCopilotOAuthFlow` を実行します（[Copilot ログイン](../a13n-harness-ui/models-and-authentication.md#github-copilot-subscription)を参照）。取得した認可は `CopilotCredentials.issued(grant, account_id=..., client_id=...)` で一度変換し、`ProcessCopilotCredentialSource` でラップしてから、`build_copilot_model(model_name, credential_source=source)` を呼び出します。
- **ChatGPT:** `OpenAIChatGPTOAuthFlow(app_name=..., host_id=..., redirect_uri="http://127.0.0.1:1456/auth/callback")` を実行し、`OpenAIChatGPTProvider(credential_source=source)` を `OpenAIResponsesModel` に渡します。

| 公開されている認証例外       | 意味                                                                     |
| ---------------------------- | ------------------------------------------------------------------------ |
| `ModelAuthenticationError`   | プロバイダーが認証を拒否した。UI に表示してよい                          |
| `CredentialRefreshError`     | 更新用の認可が拒否されたか、期限切れになった                             |
| `DeviceAuthorizationError`   | デバイスフローが `expired`、`denied`、`unsupported` のいずれかで終了した |
| `CredentialPersistenceError` | 更新で差し替えた認証情報を、使用前に永続化できなかった                   |

## Google AI Plan のサブスクリプション

Google の [AI Studio ガイド](https://aistudio.google.com/docs/google-ai-plan-in-other-apps)と [12 月 9 日の発表](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)では、Amp、Vercel fx、Nous Research Hermes Agent、Stencil Labs omp、OpenClaw、OpenCode、Earendil Pi を対象とする、2027 年 1 月 9 日までの 30 日間の試験提供が案内されています。Google の [よくある質問](https://aistudio.google.com/docs/google-ai-plan-in-other-apps#faq-unlisted-apps)では、一覧に掲載されたアプリのみを許可し、非公式のプラグインやプロキシは対象外としています。Agent Foundation は一覧に含まれていません。独自アプリケーションの登録と利用が Google から承認されていない場合は、Gemini API キーを使ってください。

- **対象:** 個人契約者またはファミリープランの管理者として Google AI Ultra の料金を支払っている、個人の `@gmail.com` アカウントを使います。18 歳以上であることが確認済みで、Ultra と Gemini API の両方を利用できる地域にいる必要があります。共有を受ける家族メンバー、Pro、Plus、Workspace、Education、Ultra for Business は対象外です。料金を支払っていない家族メンバーは、別の Ultra サブスクリプションを持っていても対象外になる場合があります。
- **割り当て:** 対象アプリとモデルには共通の月間割り当てがあり、Antigravity、Gemini アプリ、AI Studio の割り当てとは別です。割り当てを使い切ると、モデルを切り替えても回復しません。1 分間のバースト制限には 15〜60 秒後に再試行できます。残りの割り当てがない場合や、Google 検索によるグラウンディングなどの非対応機能では、そのまま処理を終了します。必要に応じて API キーを使う別のプロバイダーを設定してください。有料経路への自動切り替えはありません。
- **データ:** [無償サービスの利用規約](https://aistudio.google.com/docs/terms#unpaid-services)が適用されます。Google はプロンプト、コードのコンテキスト、ツール呼び出し、応答を記録し、製品やモデルの改善に利用する場合があります。機密コードや規制対象のコードにはこの経路を使わないでください。

Google が承認した連携では、`GoogleAIPlanClient.configured(client_id, client_secret)` または `GoogleAIPlanClient.from_environment()`（`A13N_GOOGLE_AI_PLAN_CLIENT_ID` と `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`）で登録情報を構築します。`GoogleAIPlanCredentialSource` を確認済みのアカウントに結び付け、DPoP キーと認可情報は、ログインを行ったマシンの非公開ストレージに保管してください。Google は 7 日ごとに再接続を求めます。更新時に `invalid_grant` または `invalid_dpop_proof` が返った場合も、そのマシンで再ログインが必要です。同意が完了していない場合は Gemini の権限を承認します。

推論リクエストは `GoogleAIPlanProvider(..., user_agent=..., headers=...)` で設定するか、プロバイダー定義から構築するときに `configuration.user_agent` と `extra_headers` を使います。未設定の値は `A13N_GOOGLE_AI_PLAN_USER_AGENT` と `A13N_GOOGLE_AI_PLAN_EXTRA_HEADERS`（ヘッダー名と文字列値の JSON オブジェクト）から継承できます。空のヘッダーマップを明示すると、環境変数からの補完を行いません。既定のユーザーエージェントは `agent-foundation/<version>` です。これらの設定は推論だけに適用され、モデルやリクエストコンテキストからは変更できません。認可、プロトコル、ルーティングのヘッダーは Harness が設定します。

### 試験提供に参加したアプリの実装資料

次のリリースのソースには、試験提供に参加した六つのオープンソースアプリの識別情報とヘッダーの扱いが記録されています。実装の参考資料であり、Google の登録要件ではありません。Amp は Google の一覧にありますが、連携の公開ソースは確認できませんでした。

| アプリ                                                                                                                                               | OAuth 登録                                                                                                                                       | 推論のヘッダー                                                                                                                                     | 既定の `User-Agent`                            |
| ---------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| OpenClaw `v2026.12.7`                                                                                                                                | [ソース](https://github.com/openclaw/openclaw/blob/v2026.12.7/extensions/google/plan-oauth.ts#L43-L53)                                           | [ソース](https://github.com/openclaw/openclaw/blob/v2026.12.7/packages/ai/src/providers/google-interactions-request.ts#L32-L46)                    | `openclaw/<version>`                           |
| Pi `v1.9.0`                                                                                                                                          | [ソース](https://github.com/earendil-works/pi/blob/v1.9.0/packages/coding-agent/src/core/client-identity.ts#L4-L25)                              | [ソース](https://github.com/earendil-works/pi/blob/v1.9.0/packages/coding-agent/src/utils/identity.ts#L61-L82)                                     | `pi/<version> (<platform>; <runtime>; <arch>)` |
| OpenCode `v2.5.1`                                                                                                                                    | [ソース](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L26-L32)                          | [ソース](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L175-L190)                          | `opencode/<semver>`                            |
| Vercel fx `v0.0.20`                                                                                                                                  | [ソース](https://github.com/vercel-labs/fx/blob/v0.0.20/src/core/auth/google_oauth.zig#L51-L66)                                                  | [ソース](https://github.com/vercel-labs/fx/blob/v0.0.20/src/gateway/google_gemini.zig#L1959-L1979)                                                 | `fx/<app_version>`                             |
| Nous Hermes `v1.0.0`（[公式プラグインの固定リビジョン](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/plugin-catalog/google.yaml#L1-L13)） | [ソース](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_auth.py#L205-L237) | [ソース](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_client.py#L235-L244) | `hermes-agent/<base_version>`                  |
| Stencil omp `v19.4.10`                                                                                                                               | [ソース](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/registry/oauth/google-ai-ultra.ts#L38-L47)                            | [ソース](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/providers/google-interactions.ts#L812-L842)                             | `omp/<semver>`                                 |

## モデルの HTTP クライアントと再試行を管理する

`create_model_http_client()` で、タイムアウトに上限を設け、トランスポートでの再試行（`429, 502, 503, 504`）を設定した `httpx2.AsyncClient` をアプリケーション側で管理できます。

```python
from a13n_harness.models import ModelHttpRetryConfig, create_model_http_client

async with create_model_http_client(
    timeout=120,
    connect=5,
    retry=ModelHttpRetryConfig(attempts=3, max_wait_seconds=30.0),
) as client:
    # Construct your native Provider with client and await the Run inside this scope.
    ...
```

ネットワーク経路は[外向き HTTP プロキシ](models.md#outbound-http-proxies)と [TLS 検証](models.md#outbound-tls-verification)を参照してください。HTTP トランスポートの再試行（`ModelHttpRetryConfig`）、エージェントループの検証再試行（`AgentSpec.retries`）、ストリームの中断からの復旧（`ModelRecoveryPolicy`）には、それぞれ上限を設定してください。一度の失敗による再試行が層をまたいで増幅するのを防げます。
