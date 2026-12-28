---
title: ツールと接続
description: 組み込み機能を追加し、リモートの Model Context Protocol（MCP）サーバーを接続します。OAuth 認可と、必要に応じてツールを検出する方法も説明します。
---

Service のエージェントは、**組み込みツールセット**、**プラットフォームツール**、**接続**（リモートの MCP サーバーや Composio の SaaS コネクター）を使って、実行環境、Web、外部システムを操作します。

## 組み込みツールセット

`GET /api/v1/toolsets` で利用可能なツールセットとスキーマを確認し、エージェントのリビジョンごとに有効にします。

| ツールセット | できること                                                                                 | 前提条件                                                                    |
| ------------ | ------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------- |
| `files`      | ワークスペース内のファイルの確認、検索、読み取り、編集                                     | [実行環境](environments.md)のマウント（デフォルトで有効）                   |
| `shell`      | コマンドの実行とプロセスの管理                                                             | [実行環境](environments.md)のマウント（デフォルトで有効）                   |
| `computer`   | デスクトップのスクリーンショット、ポインターとキーボードの操作、アクセシビリティ情報の取得 | デスクトップに対応したサンドボックステンプレート                            |
| `web`        | `search`、`scrape`、`fetch`、`download`                                                    | 検索とスクレイピングにはモデルのネイティブ機能または Web プロバイダーが必要 |
| `memory`     | 紐づけた Memory Space の読み取りと更新                                                     | [メモリ](memory.md)の紐づけ                                                 |
| `assets`     | 実行環境のファイルをワークスペースのアセットストアに公開                                   | エージェントのリビジョンで有効化                                            |
| `browser`    | マネージドまたは接続済みの Chromium [ブラウザー](browsers.md)の自動操作                    | スレッドへのブラウザーの紐づけ                                              |

## プラットフォームツール

**Tools → Platform tools** で必要なグループ（`agents`、`models`、`connections`、`skills`、`environment_templates`、`schedules`、`providers`、`execution`）を有効にすると、エージェントは呼び出し元の権限でワークスペースのリソースを参照・管理できます。読み取りはデフォルトで `allow`、変更には承認が必要です。

**Advanced → Tool availability** にある **Platform tools** で、選択したすべてのプラットフォームツールセットの検出方法を設定します。**Discover tools on demand → Group by source** を選ぶと、有効なツールを持つツールセットごとに検出グループが作られます。Agents と Models のように関連するツールセットをまとめるには **Custom groups** を選びます。API では `tool_search.groups.<name>.platform_groups` に `["agents", "models"]` などのツールセットのキーを指定します。

組み込みの Agent Composer は **Group by source** を使い、必要なときにプラットフォームツールの定義を読み込みます。既存のワークスペースにこの設定を適用するには、Composer の候補リビジョンをデフォルトに選びます。

## Web 検索とスクレイピング

エージェントの `web` ツールセットで、`search` と `scrape` の `backends` に優先順でバックエンドを設定します。モデルプロバイダーを優先するには `"native"` を先頭に置きます。ライブ Web アクセスはデフォルトで `true` です。キャッシュ済みの結果に限定するには `native.external_web_access: false` を指定します。ホスト側で実行したり、フォールバック先を用意したりするには、**Providers → Add provider** で登録した Web プロバイダー（Tavily、Brave Search、Firecrawl、Exa など）の ID を追加します。

```json
{
  "toolsets": {
    "web": {
      "enabled": true,
      "tools": {
        "search": {
          "enabled": true,
          "config": {"backends": ["native", "wprov_search_123"], "max_results": 5}
        },
        "fetch": {"enabled": true}
      }
    }
  }
}
```

## 接続

**Connections → New connection** または `POST /api/v1/connections` で、共有するリモートの Streamable HTTP MCP サーバーや SaaS コネクターを登録します。登録には `write`、接続の利用には `run` 権限が必要です。

```json
{
  "type": "mcp",
  "name": "Internal Knowledge Base",
  "auth": "bearer",
  "config": {
    "url": "https://mcp.internal.corp/v1",
    "tools": ["query_handbook", "search_docs"]
  },
  "credential": {"token": "secret_mcp_token_xyz"}
}
```

- 接続のメニューから **Archive** を選ぶと、デフォルトの一覧やエージェント設定の新規選択肢から非表示になります。既存のエージェントとイベント購読は引き続き接続を利用できます。**Status → Archived** で対象を探し、**Unarchive** で一覧に戻せます。
- **認証方式：** `none`、`bearer`、`headers`、`oauth` が使えます。`oauth` はブラウザーを使う `authorization_code` フローと、マシン間の `client_credentials` フローに対応し、トークンを自動更新します。`POST /api/v1/connections/{id}/test` で接続を確認し、`GET /api/v1/connections/{id}/tools` でスキーマを確認します。
- **サーバーの指示：** API で `config.authority` を設定するか、Console の **New connection** または **Details** にある **Server instructions** を使います。`operator`（System、デフォルト）は直接接続でシステム指示として適用し、`user` はユーザーレベルのコンテキストとして渡します。`none` は指示として扱わず、参照データとして渡します。必要時に検出する Tool Search グループでは、`operator` のテキストが検出結果に含まれます。設定を変えても認証情報とツールの権限は維持されます。 `user` または `none` の場合、モデルはツールカタログをデータとして読み取り、ローカルの定義ゲート（Definition Gate）を通じてツールを呼び出します。呼び出し先ツールの識別子と実行権限は変わりません。プロバイダーのネイティブ MCP、明示的な Proxy Tool Search グループ、Live セッションを使う場合は `operator` が必要です。 ゲート経由で呼び出しが成功すると、`tool_calls_limit` の上限に 2 件分として数えられます。承認時に元の引数は変更できません。
- **エージェントへの紐づけ：** `connection_tools` に項目を追加し、デフォルトの `permission`（`"ask"`、`"allow"`、`"deny"`）とツール別に上書きする `permissions` を指定します。セッション単位で秘密情報を含まないヘッダーを渡すには、`mcp_headers` を使います。接続を無効にすると、それ以降の呼び出しは直ちにブロックされます。
- **大規模なカタログからのツール検出：** スキーマを必要なときにだけ読み込むには、エージェントの `tool_search` を設定します（`{"mode": "native", "sources": {}}` または `connections` と `capabilities` を割り当てた領域別の `groups`）。対話型ツール UI については [MCP Apps を組み込む](mcp-apps.md)を参照してください。 自動 Proxy Tool Search では、これらの接続はグループに含めず、通常のツール名プレフィックスを維持します。

### Composio 接続

ワークスペース設定で `composio` コネクタープロバイダーを追加します。対象の SaaS（Jira、Slack、GitHub、Google Drive など）に接続を作成し、ブラウザーでホスト型 OAuth の手続きを済ませたら、`connection_tools` に紐づけます。

### MCP サーバーの候補

設定例は[連携ディレクトリ](https://a13n.dev/integrations/)を参照してください。[GitHub MCP の設定ガイド](https://a13n.dev/integrations/github/)では、Bearer トークンを設定し、プルリクエストの読み取りを確認できます（どちらも英語）。

運用担当者は `service.toml` で、Console に推奨 MCP エンドポイントをあらかじめ表示できます。

```toml title="service.toml"
[[providers.mcp_servers]]
key = "internal-handbook"
name = "Enterprise Handbook"
description = "Internal company wiki and documentation search"
url = "https://mcp.internal.corp/handbook"
auth = "oauth"
```

## バックエンドからツールを呼び出す

Console で **Workspace settings → Service accounts** を開き、対象アカウントの **Connection access** でアプリケーションが必要とする接続にチェックを入れます。一覧には接続済みで、有効かつアーカイブされていない接続が表示されます。同名の接続は ID、作成時刻、**Details** リンクで見分けられます。変更はすぐに反映され、書き込みツールを含め、その接続が公開するすべてのツールに適用されます。チェックを外すと直接アクセスを取り消せます。デプロイ時に個別ツールに対して付与した既存の権限は **Configured tools only** と表示され、接続の設定を変更するまでは元の範囲を維持します。

アカウントのワークスペース API キーを使います。キーには `run` 権限が必要で、接続が対象のツールを公開している必要があります。`{"arguments":{"project_id":"123"}}` のような JSON を指定して `POST /api/v1/connections/{connection_id}/tools/{tool_name}/execute` を呼び出します。接続先への認証情報は Control が渡します。

リクエストごとにツールが 1 回実行され、呼び出し ID とステータスが返ります。Composio の成功レスポンスでは、プロバイダーの結果が `result.data` に入ります。MCP の構造化された結果とコンテンツブロックは、それぞれ `result.data` と `result.content` に入ります。結果が 8 MiB を超えると `result_too_large` が返ります。呼び出し ID で実行ログを探せます。Control は識別子、ツール名、ステータス、理由を記録します。引数と結果はログの対象外です。同じリクエストを送信し直すと新しい呼び出しが始まります。書き込み結果が不明な場合は、もう一度呼び出す前に外部システムを確認してください。
