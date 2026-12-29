---
title: ACP クライアントを Harness UI に接続する
description: Zed や JetBrains で Harness UI を ACP v1 のエージェントとして使います。別プログラムから標準入出力で起動し、対話型の承認を省くこともできます。
---

macOS、Linux、Windows で `a13n-harness-ui acp` を実行すると、`stdin` と `stdout` を介して [Agent Client Protocol（ACP）](https://agentclientprotocol.com/) v1 を提供します。ローカルの Harness UI 設定を利用し、スレッドは SQLite に永続化します。診断情報は `stderr` に出力されます。

## エディターを接続する

macOS や Linux では `command -v a13n-harness-ui`、Windows PowerShell では `(Get-Command a13n-harness-ui).Source` を使って、実行ファイルの絶対パスを調べます。絶対パスで指定すれば、エディターで異なる `PATH` が使われていても起動できます。

Zed では、設定にカスタムエージェントを追加します。

```json
{
  "agent_servers": {
    "Harness UI": {
      "type": "custom",
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

JetBrains AI Assistant では、カスタム ACP エージェントを追加します（`~/.jetbrains/acp.json` で設定するクライアントの場合）。

```json
{
  "agent_servers": {
    "Harness UI": {
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

クライアントで **Harness UI** を選択します。**Set up Harness UI** が表示されたら選択し、ターミナルで Model の接続と Agent の設定を行ってから ACP セッションを再試行します。自分で `a13n-harness-ui acp --setup` を実行するか、[Harness UI のセットアップガイド](setup.md)に従っても設定できます。セットアップが完了したら短いプロンプトを送ります。対話モードでは、ツール実行の承認がエディターに転送され、**Allow once**（今回のみ許可）と **Reject once**（今回のみ拒否）から選べます。保存済みの権限ルールは変更されません。

別の設定ツリーを指定するには、グローバルフラグを `acp` の前に置きます。

```json
"args": ["--config", "/absolute/path/to/a13n-harness-ui.yaml", "acp"]
```

`acp` と `acp --setup` はどちらもグローバルフラグ `--config`、`--data-root`、`--no-update-check` に対応しています。エディターとセットアップには同じ設定パスとデータパスを指定してください。新規セッションの既定値を指定するには、`acp` の前に `--agent`、`--environment-mode`、`--environment-profile` を指定します。セッションを開き直すと、保存済みの Agent が選ばれます。スレッドは ACP で選択します。`--thread` と `--resume` は指定できません。

## 別のプログラムから実行する

`stdin` と `stdout` をパイプに設定して `a13n-harness-ui acp --unattended` を起動し、そのパイプに ACP v1 クライアントを接続します。診断情報は `stderr` から読み取ってください。

1. `initialize` を呼び出します。
2. ワークスペースの絶対パスを `cwd` に指定して `session/new` を呼び出すか、既存のセッション ID と先頭に保存されたローカルルートを指定して `session/resume` を呼び出します。再開に失敗した場合はエラーを返し、新しいセッションは作成しません。
3. `session/prompt` を送信します。応答を待ちながら `session/update` の通知を受け取り、実行中のターンを止めるには `session/cancel` を使います。ストリーミングされたテキストを最終回答として扱う前に、プロンプトへの最終結果を待ってください。

`auth/status` でローカルの認証情報を確認できます。`session/options` は外部 Agent を起動せずに Agent、Environment、Model の選択肢を表示します。`configOptions` では先に `agent` と必要に応じて `environment` を選び、その後で Model を設定します。外部 ACP Agent には Full Control と個別のログインが必要です。セッションがアイドル状態のときに `session/set_config_option` で設定を保存できます。

`session/new`、`session/load`、`session/resume`、`session/fork` では `cwd` とともに追加ディレクトリの全一覧を `additionalDirectories` で指定します。省略時は `cwd` のみを使用します。テキスト指示を追加するには `systemPrompt` に `mode: "append"` を指定します。再接続時は接続固有のディレクトリ、指示、MCP サーバーを再送信します。プロンプトには画像、音声、埋め込みリソース、リソースリンクを含められます。Harness UI はリンク先を取得しません。

`session/status` は `open` または `saved` を返します。`session/load` はテキストとツール呼び出しを再生し、`session/resume` は再生せずに再開します。`session/fork` は同じ `cwd` で独立したコピーを開きます。タイトルは `session/set_title` で変更できます。`session/close` は現在のターンを停止して Thread を保持します。`session/archive` はさらに既定の一覧から非表示にします。`session/list` に `archived: "only"` を指定して探し、`session/unarchive` で復元します。`session/delete` は Thread を完全に削除します。

無人モードでは、入力が必要なツールや有効な権限が `ask` または `deny` のツールは表示されません。外部 ACP Agent からの承認や入力の要求も拒否されます。非対話型 MCP ツールと Shell には通常の権限が適用され、人による承認が必要な Shell 呼び出しは失敗します。保存された判断待ちは、対話型 ACP セッション、TUI、または WebUI で解決できます。無人でプロンプトを 1 件だけ実行するには [`a13n-harness-ui run`](command-reference.md#run) を使用してください。

## a13n プロファイルを使う

標準の ACP クライアントでも、ツールの進捗、ローカルワークスペースに対応づけられるファイル差分、セッションのタイトル、利用できるコマンド、観測済みの使用量を表示できます。ACP の通知、コンテキスト圧縮、サブエージェントに対応するクライアントは、`initialize` 時にそれらの機能を要求できます。

### 現在のセッションを確認する

対話型の ACP セッションで `/status`、`/context`、`/usage`、`/tools`、`/work`、`/subagents`、`/executions`、`/config` を入力します。これらのコマンドはモデルを呼び出したり履歴にメッセージを追加したりせず、現在のスレッドを読み取ります。`/usage root` はルート Agent の使用量に絞り、`/usage subagents` は子孫の使用量を表示します。無人のセッションでスラッシュコマンドを使うには、明示的な有効化が必要です。

プログラムから確認するには、受理済みの `sessionId` を指定して `_a13n/inspect` を呼び出します。例えば `sections: ["context", "usage", "inventory"]` を指定すると、現在のコンテキスト占有量、スレッドで観測した累計使用量、インベントリが取得できます。同じリクエストで `transcript`、`savedOutput`、`childOutput` も取得できます。サーバーが返したカーソルと保存済み出力の対象を使用してください。プロンプトの実行中もスレッドを確認できます。

### 構造化された更新をネゴシエートする

`initialize` の応答は、`dev.a13n.harness-ui`（`version: 2`）とその機能を通知します。標準 ACP は引き続き `protocolVersion: 1` です。このプロファイルに対応するクライアントは `initialize` で次の `clientCapabilities` を送れます。

```json
{
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "events": true,
      "contextBreakdown": true,
      "slashCommands": true
    }
  }
}
```

リクエストの `version` は省略できます。指定する場合は `2` である必要があります。`events` を有効にすると、`_a13n/event`、使用量の詳細レポート、引用のパッチが送られます。引用のパッチは空の `agent_message_chunk` で、注釈先テキストのネイティブ `messageId` を含みます。`contextBreakdown` はテキストの文字数の内訳を追加します。`slashCommands` は無人セッションでローカルコマンドを有効にします。これらを指定しなくても、標準の ACP 更新を受け取り、`_a13n/inspect` で情報を取得できます。

現在のコンテキストウィンドウと判明している米ドル建ての累計費用の表示には `usage_update` を使います。プロンプトの結果に含まれる `usage` は現在のターンの計測値です。プロファイルのメタデータに含まれるスレッドの合計値は、ルートと子孫の使用量を区別し、費用が不明なモデルも示します。使用量レポートのチャンクは変化を示すので、集計表示にはスレッドの合計値を使ってください。

ID を使って追加指示を送るには、プロンプトの `_meta` のプロファイル名前空間に、新しい `turnId` とブロックごとの `inputIds` を指定します。`_a13n/input_accepted` は、入力が主リクエストに取り込まれたことを示します。`_a13n/steer` は `sessionId`、`turnId`、`inputId`、`text` で実行中のターンを指定します。接続が切れた場合や `delivery: "unknown"` の場合は、同じ追加指示を再送しないでください。成功時は、プロンプト結果のプロファイルメタデータに、確定した回答を示す `finalMessage` が利用可能な場合に含まれます。

### セッション限定の MCP サーバーを渡す

セッションを開くたびに、信頼できる stdio、Streamable HTTP、SSE のサーバーを `mcpServers` に指定します。リモートには HTTPS を使用します。ループバックでは認証ヘッダー付きの HTTP も利用できます。サーバーは Run で必要になった時点で起動します。

**`--unattended` で `unattendedSafeMcpServers` を省略すると、指定したすべてのサーバーが起動可能になります。** すべて禁止するには `[]` を渡します。制限する場合は次の例のように許可する名前を列挙します。ツールの権限は引き続き適用され、ユーザーへの入力要求は無効です。除外されたサーバーは `omittedMcpServers` で確認できます。

```json
{
  "cwd": "/absolute/path/to/workspace",
  "mcpServers": [
    { "name": "repo-tools", "command": "/absolute/path/to/mcp-server", "args": [], "env": [] }
  ],
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "unattendedSafeMcpServers": ["repo-tools"]
    }
  }
}
```

`_meta["dev.a13n.harness-ui"].omittedMcpServers`: `[{"name": "...", "reason": "unattended_safety_not_declared"}]`

Project、スレッド、Inbox の管理には、別途 [WebUI の管理用 MCP エンドポイント](http-api.md#manage-projects-threads-and-inbox-over-mcp)を利用してください。

> [!WARNING]
> ACP プロセスは Harness UI で設定した Environment 上で動きます。エディター側のサンドボックスルールは適用されません。stdio MCP コマンドは ACP のホスト上で直接実行されるため、信頼できるものだけを指定してください。
