---
title: ネイティブツールと Web プロバイダー
description: Harness UI でホストの Web 検索とスクレイピング、外部の Web プロバイダー、モデルプロバイダーのネイティブツール、AI 画像の生成と保存を設定します。
---

Agent の **Web options** を開き、Search と Scrape で使う **Backends** を個別に選びます。**Native** では、対応するモデルプロバイダーを利用し、必要に応じて設定順にホスト側のバックエンドへフォールバックします。Fetch と Download はこれらとは独立して、ホストの HTTP クライアントを使います。

| 操作                                           | Capability                                      | 実行主体・保存先                                |
| ---------------------------------------------- | ----------------------------------------------- | ----------------------------------------------- |
| 公開 Web ページを検索・閲覧する                | `web`                                           | Harness UI または Model のプロバイダー          |
| URL からディスクにダウンロードする             | ホストの `web` ダウンロード                     | 選択中の Environment の書き込み可能なストレージ |
| 画像を生成して保存する                         | `native_image_generation`                       | プロバイダーで生成し、スレッドの `tmp/` に保存  |
| Project のファイルを対象にコードを実行する     | Environment のシェル                            | 選択中の Environment                            |
| プロバイダー側でコード実行・ファイル検索を行う | `NativeTool`（`code_execution`、`file_search`） | Model のプロバイダーの環境                      |

ウィザードを使うには `a13n-harness-ui setup` または WebUI の **Add Agent** を開きます。Agent の YAML を直接編集する場合は、`a13n-harness-ui config validate` で確認してください。

## ホストの Web Capability と組み込みプロバイダー

ホストの組み込み Web バックエンド（`DuckDuckGoSearchProvider`、`HtmlScrapeProvider`、`HttpxWebClient`）に API キーは不要です。JavaScript で描画され、操作が必要なサイトには[ホストブラウザー](host-browser.md#browse-on-the-host)を使います。

```yaml title="agents/web-reader.yaml"
schema_version: "1"
kind: agent
id: agent-web-reader
name: Web reader
model: model-primary
instructions: Read the requested sources and cite the URLs used.
capabilities:
  - capability: web
    configuration:
      search: {backends: [default]}
      scrape: {backends: [default]}
```

モデルプロバイダーを優先するには `native` を先頭に置きます。`default` はローカルの DuckDuckGo 検索または HTML スクレイピングを選択し、`[]` はその操作を無効にします。ドメイン制限を適用できるのは、ホストで実行する場合です。

### Web プロバイダーのアカウント

外部の検索・スクレイピングアカウント（`tavily`、`exa`、`firecrawl`、`brave`、`jina`、`perplexity`、`serpapi`、`keenable` など）は **Settings → Connections → Web providers** または `web_providers/*.yaml` で登録します。その後、`backends: [web-provider-research, default]` のように ID を参照します。

```yaml title="web_providers/research.yaml"
schema_version: "1"
kind: web_provider
id: web-provider-research
name: Research search
type: tavily
configuration: {}
credential:
  api_key: {env: TAVILY_API_KEY} # or {credential_ref: key-research}
```

## ネイティブ検索と画像生成

ネイティブ検索は `web`、画像生成は `native_image_generation` で設定します。`search.native` には `search_context_size`、`external_web_access`（既定値は `true`。OpenAI Responses の検索をキャッシュのみに限定するには `false`）、`user_location`、`max_uses`、`provider_settings` を指定できます。`scrape.native` には `max_uses` と `provider_settings` を指定できます。

```yaml title="agents/creative.yaml — capabilities fragment"
capabilities:
  - capability: native_image_generation
    configuration:
      output_format: png
      provider_settings:
        openai:
          quality: auto
  - capability: web
    configuration:
      search:
        backends: [native, default]
        native: {search_context_size: high}
      scrape: {backends: [default]}
```

生成した画像はスレッドの `tmp/` に自動保存されます。長期保存する成果物は Project のディレクトリにコピーしてください。Model のアダプターが対応する、プロバイダー側で実行されるツールを追加するには、その数だけ `NativeTool` を指定します。

| Capability / `NativeTool` の `kind`    | 主な `configuration` の項目                                                                                                            |
| -------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `native_image_generation`              | `output_format`、`provider_settings`（Harness UI は画像をスレッドの `tmp/` に保存します）                                              |
| `NativeTool`（`kind: code_execution`） | プロバイダー側のサンドボックスで計算します。ローカルの Project ファイルにはアクセスしません                                            |
| `NativeTool`（`kind: x_search`）       | xAI のネイティブ X 検索（例：`allowed_x_handles`）                                                                                     |
| `NativeTool`（`kind: file_search`）    | `file_store_ids: [vs_your_store_id]`（プロバイダーのベクトル・ファイルストア ID）                                                      |
| `NativeTool`（`kind: mcp_server`）     | `id`、公開 `url`、`allowed_tools`（プロバイダーが接続します。ローカルまたは認証が必要なサーバーには[ホストの MCP](mcp.md) を使います） |
| `NativeTool`（`kind: advisor`）        | `model`（プロバイダーのアドバイザーモデル ID）と `max_tokens`                                                                          |
