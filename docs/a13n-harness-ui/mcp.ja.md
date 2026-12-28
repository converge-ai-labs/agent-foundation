---
title: MCP サーバー
description: Harness UI で stdio や Streamable HTTP の MCP サーバーに接続し、OAuth DCR とツールフィルターを設定します。Host が保持する接続と、サーバーからのユーザー入力要求にも対応します。
---

Model Context Protocol（MCP）サーバーは、三つの手順で接続できます。ルートの `a13n-harness-ui.yaml` に隣接する `mcp/*.yaml` にサーバーを登録します（**Settings → Connections → MCP** からも登録できます）。次に、Agent または Project でサーバーを選び、`a13n-harness-ui config validate` で設定を検証します。

## MCP サーバーを追加する

リモートの **Streamable HTTP** またはローカルの **stdio コマンド**のどちらかのトランスポート設定を、`mcp/` に保存します。

そのまま使える YAML は[連携ディレクトリ](https://a13n.dev/integrations/)にあります。Bearer トークンの設定例と読み取り専用の確認手順は、[GitHub MCP の設定ガイド](https://a13n.dev/integrations/github/)を参照してください（どちらも英語）。

```yaml title="mcp/docs.yaml — Streamable HTTP サーバー"
schema_version: "2"
kind: mcp_server
id: mcp-docs
name: Documentation service
transport:
  url: https://mcp.example.com/mcp
  init_timeout_seconds: 20
  headers:
    Authorization:
      env: DOCS_MCP_AUTHORIZATION
```

```yaml title="mcp/local.yaml — stdio コマンドのサーバー"
schema_version: "2"
kind: mcp_server
id: mcp-local
name: Local tools
transport:
  command: /absolute/path/to/mcp-server
  arguments: ["--readonly"]
  environment:
    API_TOKEN:
      env: LOCAL_MCP_TOKEN
```

サーバーを有効にするには、Agent（`agents/*.yaml`）に `mcp_servers: [mcp-docs]` を追加するか、Project の `defaults.mcp_servers` または会話設定でサーバーを選びます。`null` はデフォルトを継承し、`[]` はサーバーを一つも選ばないことを示します。標準的なクライアント設定の JSON `{"mcpServers": {...}}` を **Settings → Connections** に貼り付けることもできます。

## MCP のフィールドリファレンス

| フィールド               | 用途                                                                                                                                                                                     |
| ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_version`, `kind` | `"2"` と `mcp_server`                                                                                                                                                                    |
| `id`, `name`             | `mcp-` で始まる一意の ID と表示名                                                                                                                                                        |
| `transport`              | `{url, init_timeout_seconds, headers, oauth}`（HTTPS、またはヘッダーなしのループバック HTTP）か、`{command, arguments, environment}`（Host で起動）のどちらか                            |
| `tools`                  | `null` または省略（すべてのツール）、`[]`（ツールなし）、または `[exact_name, ...]`（完全一致の許可リスト）                                                                              |
| `tool_prefix`            | `true` はサーバー ID からプレフィックスを生成し、文字列はプレフィックスを明示的に指定し、`false` は元のツール名を使います。                                                              |
| `object_ref_tools`       | [Object Reference Transport](../a13n-harness/capabilities.md#object-reference-transport) を有効にするツールの一覧またはパターン（任意）                                                  |
| `expose_roots`           | スレッドに保存されたローカルルートを共有します。デフォルトは stdio では `true`、HTTP では `false` です。                                                                                 |
| `on_error`               | MCP 接続の開始に失敗した場合、`skip`（既定値）はサーバーをスキップし、`raise` は起動エラーを送出します。                                                                                 |
| `authority`              | サーバーの指示の適用方法：`operator`（デフォルト。直接接続ではシステム指示）、`user`（ユーザーコンテキスト）、`none`（参照データ）。リソースのシリアライズ時はデフォルト値を省略します。 |

`authority` はリソースの直下か、`mcpServers` 内の名前付きエントリに設定します。WebUI で既存のサーバーを編集するには、**Settings → Connections** を開いてサーバーを選び、**Advanced → Server instructions** を変更します。エディターでは保存済みの認証情報は表示されず、ツールの権限も変わりません。

`user` または `none` の場合、モデルはツールカタログをデータとして読み取り、ローカルの定義ゲート（Definition Gate）を通じてツールを呼び出します。呼び出し先ツールの識別子と実行権限は変わりません。プロバイダーのネイティブ MCP、明示的な Proxy Tool Search グループ、Live セッションを使う場合は `operator` が必要です。 ゲート経由で呼び出しが成功すると、`tool_calls_limit` の上限に 2 件分として数えられます。承認時に元の引数は変更できません。

MCP Roots を使うと、サーバーはスレッドに保存されたローカルディレクトリを、名前と `file://` URI で取得できます。Project にひもづかないスレッドのローカルディレクトリも対象ですが、Device のバインディングは対象外です。Project の編集が反映されるのは、新しいスレッドのデフォルト設定だけです。既存のスレッドに反映するには、**Apply Project environments** を使ってください。

アップグレードすると、このフィールドがない既存の stdio サーバーにも Roots が渡されるようになります。コマンドで起動するサーバーにパスを渡さない場合は、`expose_roots: false` を設定してください。HTTP サーバーで `expose_roots: true` にするのは、ローカルの絶対パスを共有できるほど信頼できる相手に限ってください。このフィールドはリソースの直下か、`mcpServers` 内の名前付きエントリに置きます。

### リテラル値とシークレット参照

**Settings → Connections → MCP servers** でサーバーを選びます。`transport.headers` または `transport.environment` で **Environment variable**（`{env: VAR_NAME}`）を選ぶと、認証情報をファイルに書き込まずに済みます。**Saved value** はファイルに平文で保存します。行をそのままにすると既存の値を保持し、**Replace** で更新、行の削除で値を削除できます。接続とツールの選択は別々に保存してください。

## ツール名とプレフィックス

WebUI では、サーバーの **Advanced → Tool prefix** を開きます。YAML のサーバーリソースまたは `mcpServers` のエントリでも `tool_prefix` を設定できます。たとえば、`mcp-openviking` サーバーの `write` ツールは、デフォルトで `openviking_write` という名前で公開されます。名前の似たサーバーを区別するにはカスタムプレフィックスを指定し、`write` のまま使うには **None (raw names)** を選びます。

| ツール名を指定する場所                   | 使う名前                                                            |
| ---------------------------------------- | ------------------------------------------------------------------- |
| サーバーの `tools` と `object_ref_tools` | `write` のようにサーバーが定義する元の名前                          |
| ツールの権限ルール                       | `mcp/mcp-openviking/write` のようにサーバー ID と元の名前を含む形式 |
| Agent の `tools`                         | `openviking_write` のように、モデルに表示される正規名               |

Tool Search のグループを使うと、自動プレフィックスはグループ名に置き換わります。たとえば `openviking` グループでは、モデルはグループ名とグループ内の名前を指定して `write` を呼び出します。Agent の `tools` の許可リストには `openviking__write` と書きます。グループ名と異なるカスタムプレフィックスは、グループ内の名前に残ります。カスタムプレフィックスがグループ名と同じ場合は、重複を避けるために省略されます。

## OAuth 認可

OAuth Dynamic Client Registration（DCR）に対応する HTTPS サーバーでは、`headers` を省略し、`transport.oauth` を設定します。

```yaml title="mcp/oauth-docs.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-oauth-docs
name: OAuth documentation service
transport:
  url: https://mcp.example.com/mcp
  oauth:
    registration: dcr
    scope: read
```

WebUI で **Settings → Connections** を開き、サーバーを選んで **Connect** をクリックし、ブラウザーで同意手続きを完了します。WebUI をリモートにデプロイする場合は、公開用の HTTPS オリジンを正確に `webui.allowed_origins` に設定し、`/oauth/mcp/callback` にルーティングしてください。同じデータルートを共有する WebUI と TUI の各 Run で、トークンは自動で更新されます。

## 接続の有効期間とプロトコル

- **Run ごとの接続と Host が保持する接続：** デフォルトでは、MCP クライアントは Run ごとに接続を開きます。`a13n-harness-ui.yaml` の `mcp.host_owned_servers` にサーバー ID を追加すると、Run をまたいで接続を開いたままにできます。接続の確認や切断には、`mcp_status` または WebUI の **Connections** を使います。
- **プロトコルの上書き：** 特定のリビジョンが必要な MCP サーバーでは、`mcp.protocol_overrides` をサーバー ID ごとに設定します（`auto`、`legacy`、`2026-07-28` のいずれか）。

## MCP サーバーからのユーザー入力要求

接続中の MCP サーバーがフォーム入力や URL の確認を求めると、Harness UI は WebUI または TUI に対話型のカードを表示します。カードはツールの iframe の外に表示され、フォームの内容を添えて `accept` するか、`decline` または `cancel` を選べます。
