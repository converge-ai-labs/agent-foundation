---
title: コマンドリファレンス
description: a13n-harness-ui のすべての CLI サブコマンド、グローバルフラグ、対話型 TUI のスラッシュコマンド（/agent、/model、/steer、/goal、/resume）を確認できます。
---

シェルコマンドで Harness UI を起動・管理し、TUI 内の会話はスラッシュコマンドで操作します。まず次の表から用途に合うコマンドを選び、詳しい引数はリファレンスを参照してください。

| やりたいこと                           | コマンド                                          | ガイド                                             |
| -------------------------------------- | ------------------------------------------------- | -------------------------------------------------- |
| 最初の Agent を設定する                | `a13n-harness-ui setup`                           | [初回セットアップ](setup.md)                       |
| ターミナルで会話する                   | `a13n-harness-ui`                                 | [TUI の使い方](everyday-use.md)                    |
| ブラウザーで会話する                   | `a13n-harness-ui webui`                           | [WebUI](webui.md)                                  |
| ACP エディター・クライアントを接続する | `a13n-harness-ui acp`                             | [Agent Client Protocol](agent-client-protocol.md)  |
| スクリプトからプロンプトを一つ実行する | `a13n-harness-ui run "PROMPT" --format json`      | [自動化](automation-and-troubleshooting.md)        |
| 設定ファイルを探す・検証する           | `a13n-harness-ui config path` / `config validate` | [設定](configuration.md)                           |
| ローカルの実行環境を確認する           | `a13n-harness-ui environment status`              | [Environment](environments-and-projects.md)        |
| 認証を確認する                         | `a13n-harness-ui auth status`                     | [Model とアカウント](models-and-authentication.md) |

## シェルからの呼び出し方

```console
a13n-harness-ui [GLOBAL OPTIONS] [COMMAND] [COMMAND OPTIONS]
```

グローバルオプションはコマンドの前に置きます。例えば、別の設定ツリーを検証するには次のようにします。

```bash
a13n-harness-ui --config ./a13n-harness-ui.yaml config validate
```

`COMMAND` を省略すると TUI を開きます。`a13n-harness-ui run --help` のように、どの階層でも `-h` または `--help` を使えます。ヘルプと `--version` は App、データベース、Model、Environment を初期化せずに終了します。

大文字の引数には実際の値を指定します。構文の説明で角括弧に入った引数は省略可能です。表ではパーサーの既定値と、[設定](configuration.md)から読み込む値を区別しています。

### グローバルオプション

| オプション              | 値                        | 指定した場合の動作                                                                          |
| ----------------------- | ------------------------- | ------------------------------------------------------------------------------------------- |
| `--config`              | YAML のパス               | 設定ツリーを選択します。デフォルトのルートは `~/.a13n-harness-ui/a13n-harness-ui.yaml` です |
| `--data-root`           | ディレクトリのパス        | ローカルのデータルートを上書きします                                                        |
| `--resume`              | スレッド ID               | 保存済みの会話を開きます                                                                    |
| `--agent`               | Agent ID                  | 新しい会話で使う Agent を選択します                                                         |
| `--environment-mode`    | `full-control`、`sandbox` | 新しい会話で使う組み込みモードを選択します                                                  |
| `--environment-profile` | プロファイル ID           | 新しい会話で使うカスタムプロファイルを選択します                                            |
| `--display`             | `concise`、`detailed`     | `display.mode` を上書きします。設定上の既定値は `concise` です                              |
| `--no-update-check`     | フラグ                    | この起動ではターミナルや WebUI の更新確認を省略します                                       |
| `--version`             | フラグ                    | インストール済みのバージョンを出力して終了します                                            |

これらのオプションはデフォルトで未指定で、フラグの既定値は false です。`--environment-mode` と `--environment-profile` は併用できません。`--resume` は新規会話用の Agent、Environment、タイトルの上書きと併用できません。先に会話を再開し、その後 TUI で選択を変えてください。

## コマンド

以下の見出しは、`a13n-harness-ui` に続けて指定するサブコマンドです。`--format text|json` が使える場合、デフォルトは `text` です。認証やプラグインのコマンドはローカルストアを変更する場合があります。`config` の問い合わせもアプリケーションの状態を開きます。

### `webui`

ブラウザー向けサーバーをフォアグラウンドで起動します。他のマシンからアクセスできるようにする前に、[WebUI のアクセス設定](webui.md)を済ませてください。

| オプション                                                        | デフォルト         | 用途                                                                            |
| ----------------------------------------------------------------- | ------------------ | ------------------------------------------------------------------------------- |
| `--host ADDRESS`                                                  | `127.0.0.1`        | 待ち受ける IPv4 または IPv6 のアドレス                                          |
| `--port PORT`                                                     | `8765`             | TCP ポート（1〜65535）                                                          |
| `--apikey KEY`、`--api-key KEY`                                   | 未指定             | `A13N_HARNESS_UI_API_KEY` を上書きします。値はシェル引数に表示されます          |
| `--dangerous-skip-permissions`、`--dangerously-bypass-permission` | 無効               | Web 認証を無効にします。Agent の権限は変わりません                              |
| `--share-computer` / `--no-share-computer`                        | 有効               | ホストの Files、Git の Changes、Terminal をサーバーの OS アカウントで共有します |
| `--browser-no-sandbox` / `--browser-sandbox`                      | サンドボックス有効 | `A13N_HARNESS_UI_BROWSER_NO_SANDBOX` を上書きします                             |

`--no-share-computer` を指定すると、ホストブラウザーのドロワー、検出、自動操作も無効になります。ホストの共有は Agent の権限から独立しています。

ブラウザーのホストは Chromium のサンドボックスを有効にし、root 以外で実行してください。別途隔離したホストでサンドボックスを無効にする場合は明示的な指定が必要で、指定なしの root 実行は拒否されます。環境変数でサンドボックスを無効にしている場合も、`--browser-sandbox` で保護を復帰できます。[ブラウザー実行ファイルの上書き](configuration.md#host-browser)は別途設定します。

### `envd update`

App を開かずにネイティブの Envd を更新します。そのインストールを利用しているデーモンを先に停止してください。実行ファイルを上書き指定しない場合は、Python クライアントが選択した管理対象バージョンを準備します。

| オプション          | デフォルト | 用途                                                                                                     |
| ------------------- | ---------- | -------------------------------------------------------------------------------------------------------- |
| `--executable PATH` | 未指定     | `PATH` にある単独の実行ファイルを更新します                                                              |
| `--version VERSION` | 未指定     | ネイティブのバージョンを厳密に指定します。管理対象のインストールはクライアントのバージョンに固定されます |
| `--check`           | 無効       | インストールせずにアップデートの内容を確認します                                                         |
| `--force`           | 無効       | 選択したバージョンを再インストールします。`--check` とは併用できません                                   |

更新手順は [Envd のメンテナンス](automation-and-troubleshooting.md#logs-updates-and-exit)を参照してください。

### `update`

現在の uv-tool によるインストールをその場でアップグレードします。このコマンドに追加の引数はなく、再確認を求めずに進みます。TUI やセットアップは起動しません。

### `setup`

対話型の初回セットアップで Model、コンテキスト予算、実行権限を設定します。`--advanced` を追加すると、コンテキスト、推論、ツールのレビュー、サブエージェント、指示を明示的に選べます。

### `add agent`

既存の Agent とデフォルトをそのままに、新しい Agent を作成します。推論、ツールのレビュー、指示をカスタマイズするには `--advanced` を追加します。

### `add model`

Agent を作成・変更せず、再利用可能な Model を作成します。サブスクリプションのコンテキストと推論の設定をカスタマイズするには `--advanced` を追加します。

### `run`

プロンプトを一つ送信し、処理が終わったら終了します。スクリプトでスレッド ID、状態、構造化された結果が必要な場合は `--format json` を使います。

```bash
a13n-harness-ui run "Reply with one short sentence." --format json
```

| 引数またはオプション               | デフォルト | 用途                                                      |
| ---------------------------------- | ---------- | --------------------------------------------------------- |
| `PROMPT`                           | 必須       | プロンプトのテキスト。空白を含む場合は引用符で囲みます    |
| `--resume THREAD_ID`               | 未指定     | 保存済みのスレッドを継続します                            |
| `--agent AGENT_ID`                 | 未指定     | 新規スレッドで使う Agent を選びます                       |
| `--environment-mode MODE`          | 未指定     | 新規スレッドで `full-control` または `sandbox` を選びます |
| `--environment-profile PROFILE_ID` | 未指定     | 新規スレッドでカスタムプロファイルを選びます              |
| `--title TITLE`                    | 未指定     | 新規スレッドに名前を付けます                              |
| `--format text\|json`              | `text`     | 出力形式を選びます                                        |

`run` は常に無人で実行されます。承認が必要な作業には対話型インターフェースを使ってください。`run --resume` はスレッドに保存された Project とルートを保持します。保留中の判断により実行を開始できない場合は、対話型インターフェースで解決してから再試行します。

### `acp`

macOS、Linux、Windows で `stdin` と `stdout` を介して [Agent Client Protocol v1](agent-client-protocol.md) を提供します。診断情報は `stderr` に出力します。

| オプション     | デフォルト | 用途                                                                                 |
| -------------- | ---------- | ------------------------------------------------------------------------------------ |
| `--unattended` | 無効       | 人の入力を要するツールを除外し、今回限りの権限リクエストをクライアントに転送しません |
| `--setup`      | 無効       | 対話型の `setup` を開いて Model を接続します。`--unattended` とは併用できません      |

グローバルフラグの `--config`、`--data-root`、`--no-update-check` は `acp` の前に指定できます。ACP ではスレッドをプロトコル経由で選び、設定済みの Agent と Environment のデフォルトを使うため、`--resume`、`--agent`、`--environment-mode`、`--environment-profile` は拒否されます。

### `storage compact`

ローカルの SQLite メタデータデータベースで未使用の領域を解放します。選択したデータルートを使う Harness UI App と外部 SQLite クライアントをすべて閉じてから実行してください。データベースの最大 2 倍分の空き領域を確保します。

| オプション               | デフォルト | 用途                                                                    |
| ------------------------ | ---------- | ----------------------------------------------------------------------- |
| `--busy-timeout SECONDS` | 30 秒      | SQLite のロックを待つ最長時間（0〜60 秒）。ロック待ちにのみ適用されます |

### `config path`

`configuration_path` と `data_root` を出力します。最初の値から、ルート YAML と同じ階層のリソースディレクトリを探せます。`--format text|json` を指定できます。

### `config validate`

選択した設定ツリーを検証し、ローカルの YAML やスキーマのエラー、Capability の警告を報告します（`--format text|json`）。検証後にテストプロンプトを送り、プロバイダーや MCP への接続を確認してください。

### `config show`

受理済みの設定を表示します。`--format text|json` を指定できます。ファイルの編集が検証に失敗している場合、受理済みの設定はディスクにある現在のファイルと異なることがあります。

### `config subagents`

パッケージ組み込みのサブエージェントと、含まれるかどうかを一覧表示します。`--format text|json` を指定できます。

### `import subagents`

外部のサブエージェント定義の変換結果をプレビューします。候補を確認した後、`--apply` を付けて実行し直すと、インポート可能な候補を書き込みます。

```bash
a13n-harness-ui import subagents --product codex --scope project --project-root .
```

| オプション            | デフォルト       | 用途                                             |
| --------------------- | ---------------- | ------------------------------------------------ |
| `--product PRODUCT`   | 必須             | `claude-code`、`cursor`、`codex` のいずれか      |
| `--scope SCOPE`       | 必須             | `user` または `project`                          |
| `--project-root PATH` | 未指定           | ソースディレクトリ。Project スコープでは必須です |
| `--user-home PATH`    | ユーザーのホーム | ユーザースコープのソースとなるホームディレクトリ |
| `--apply`             | 無効             | インポート可能な候補をすべて書き込みます         |
| `--format text\|json` | `text`           | 出力形式を選びます                               |

インポートでは変換したサブエージェントファイルを書き込みます。使いたい項目は [Agent の設定](agents-and-subagents.md)で選択してください。

### `plugin install`

`plugin install REPOSITORY` で Git から Content Plugin をインストールします。リポジトリに複数のプラグインがある場合は `--plugin ID`、ブランチ、タグ、コミットを指定する場合は `--ref REF` を使います。どちらもデフォルトでは未指定です。`--format text|json` を指定できます。

### `plugin list`

インストール済みの Content Plugin と、編集できるインストール先を一覧表示します。`--format text|json` を指定できます。

### `plugin uninstall`

`plugin uninstall PLUGIN_ID` でプラグインを削除します。追加の確認なしで、ローカルの編集も含めてインストール先のディレクトリが完全に削除されます。編集内容は実行前にバックアップしてください。`--format text|json` を指定できます。

### `environment list`

利用可能な Environment のモードとプロファイルを一覧表示します。`--format text|json` を指定できます。

### `environment status`

ローカルの Envd のインストールとランタイムの状態を確認します。ダウンロード、デーモンの起動、デスクトップ権限の要求は行いません。`--format text|json` を指定できます。

### `environment check`

保存済みのデフォルトは変更せず、組み込みプロファイルを準備して利用できるか確認します。準備の際に対応する Envd のバージョンをダウンロードする場合があります。

```bash
a13n-harness-ui environment check --profile environment-envd
```

`--profile` には `environment-native`、`environment-envd`、`environment-desktop`、`environment-sandbox` を指定できます。デフォルトは `environment-envd` です。`--format text|json` も指定できます。終了コードの `0` は準備済み、`1` は準備失敗を表します。

`environment-desktop` を確認する場合は、先にランタイムの設定で Computer Use を有効にし、Harness UI を再起動してください。チェック時に Harness ホストの OS 権限を求めることがあります。[ローカル Envd のセットアップ](environments-and-projects.md#manage-local-envd)を参照してください。

### `environment configure`

プロファイルを準備して、新規会話のデフォルトに保存します。`--profile` は必須で、選べる値は `environment check` と同じです。`--format text|json` も指定できます。

成功時は `0`、準備に失敗した場合は `1` で終了し、従来のデフォルトを保持します。既存のスレッドの選択は変わりません。デスクトップの準備には `environment check` と同じ前提条件が適用されます。

### `doctor`

App と拡張機能の診断情報を確認します。`--format text|json` を指定できます。報告された症状に対する次の確認項目は、[トラブルシューティング](automation-and-troubleshooting.md)を参照してください。

### `extensions`

インストール済みの拡張機能と、OAuth Model プロバイダーの診断情報を一覧表示します。`--format text|json` を指定できます。

### `app-sdk types`

`app-sdk types DESTINATION` で、インストール済みの App Plugin ブラウザー SDK v1 の TypeScript 宣言をエクスポートします。出力先に `-` を指定すると標準出力に書き込みます。

```bash
a13n-harness-ui app-sdk types app-sdk-v1.d.ts
```

### `auth status`

`auth status [PROVIDER]` で Model の認証状態を確認します。任意のプロバイダーには `chatgpt`、`codex`、`grok`、`copilot`、インストール済みの OAuth Model プロバイダーのキーのいずれかを指定します。`--format text|json` を指定できます。

### `auth key list`

シークレットの値を返さず、保存済みの API キーの参照を一覧表示します。`--format text|json` を指定できます。

### `auth key set`

`auth key set REFERENCE`（例：`auth key set key-primary`）でキーを保存します。シークレットは入力内容が表示されないプロンプトで入力します。コマンドラインに含めるのは参照のみです。

### `auth key delete`

`auth key delete REFERENCE` でキーを削除します。`--yes` を指定しない限り、確認を求めます。削除したキーを参照する Model では、再び認証するために代わりのキーが必要です。

### `auth sources`

`auth sources PROVIDER` でアカウントの取得元を一覧表示します。指定できる値は `chatgpt`、`codex`、`grok`、`copilot` です。Copilot では取得元とアカウントを、ChatGPT ではネイティブの登録を選べます。`--format text|json` を指定でき、認証情報は表示されません。

### `auth select`

このデータルートに紐づくアカウント・取得元を置き換えます。まず `auth sources copilot` を実行し、表示されたログインから選択します。

```bash
a13n-harness-ui auth select copilot --source native --account YOUR_GITHUB_LOGIN
```

`PROVIDER`、`--source`、`--account` は必須です。`--source` には `native` または `copilot_cli_file` を指定します。ファイルパスの解決はホストが行います。プロバイダーの構文は `auth sources` と同じです。Copilot では両方の取得元が使えます。ChatGPT では `native` と、`auth sources chatgpt` が返す登録キーを指定します。`--format text|json` を指定できます。

### `auth logout`

`auth logout PROVIDER` で選択したローカルの認証情報を削除します。プロバイダーには `chatgpt`、`codex`、`grok`、`copilot`、インストール済みの OAuth Model プロバイダーのキーのいずれかを指定します。プラグインではデフォルトアカウントからサインアウトします。`--format text|json` を指定できます。

共有の Copilot CLI ファイルを取得元にしている場合は、そのファイルから選択したアカウントの対象トークン項目も削除されるため、Copilot CLI にも影響します。他のアカウントはそのままで、ホストは代替の取得元を自動選択しません。

### `login`

`login PROVIDER` で認証します。プロバイダーには `chatgpt`、`codex`、`grok`、`copilot`、またはインストール済みの OAuth Model プロバイダーのキーを指定します。

| オプション                                  | デフォルト               | 用途                                                         |
| ------------------------------------------- | ------------------------ | ------------------------------------------------------------ |
| `--allow-account-switch`                    | 無効                     | 保存済みの別のアカウントへの置き換えを許可します             |
| `--device-code` / `--browser`               | `--device-code`          | デバイス認可またはローカルブラウザーのコールバックを選びます |
| `--method device\|browser\|manual_callback` | プロバイダーのデフォルト | 宣言されている OAuth 方式を選びます                          |
| `--format text\|json`                       | `text`                   | 出力形式を選びます                                           |

ChatGPT のデフォルトのフローでは、コールバック URL を貼り付けます。Codex と Grok はローカルブラウザーのコールバックに対応しています。Copilot はデバイス認可のみに対応し、デフォルトで公開の Copilot App の ID を使います。サブスクリプション利用者が OAuth App を登録する必要はありません。権限と互換性は [Copilot のセットアップ](models-and-authentication.md#github-copilot-subscription)を参照してください。

## スラッシュコマンド

TUI の入力欄で使います。Tab で引数を補完し、`/help` または `/?` でヘルプ、`/help COMMAND` で特定のコマンドの説明を表示します。セットアップとログインはシェルから実行し、保留中の承認や質問への回答には TUI の対話型の選択画面を使ってください。

コマンドは用途別にまとめています。「実行中」は、Agent の作業中にパーサーがそのコマンドを受け付けるかどうかを示します。操作対象が利用可能である必要があります。作業中に Enter を押すと下書きのテキストと添付ファイルが追加指示として送信されます。

### 会話と入力

| コマンド                 | 実行中 | 用途                                                           |
| ------------------------ | ------ | -------------------------------------------------------------- |
| `/new`                   | 不可   | 保存済みの履歴を残したまま、新しい会話を開始します             |
| `/btw [question]`        | 可     | 一時的な別の会話を開きます                                     |
| `/resume [thread-id]`    | 不可   | 保存済みの会話を検索、プレビュー、命名、再開します             |
| `/history`               | 不可   | 保持済みメッセージを閲覧します。Ctrl+T でも開けます            |
| `/notes`                 | 不可   | 表示上限の範囲で保存済みのノートを読みます                     |
| `/goal task description` | 不可   | 完了条件の点検と上限付きの継続を伴う目標ベースの作業を始めます |
| `/attach path`           | 可     | 下書きにファイルや画像を追加します                             |
| `/paste-image`           | 可     | TUI のホストのクリップボードから画像を読み取ります             |
| `/recover`               | 不可   | 未送信のプロンプトを復元します                                 |
| `/review request-id`     | 不可   | 選択中の継続データに照らして保留中のリクエストを確認します     |
| `/steer message`         | 可     | 追加指示を受け付けるルート操作に指示を送ります                 |
| `/cancel`                | 可     | 実行中の Run を停止します                                      |
| `/quit`、`/exit`         | 可     | 保存済みの会話の状態を保持し、TUI を終了します                 |

`/steer` は、引用符や改行を含め、コマンドの後ろのメッセージを変更せずに渡します。追加指示はグローバルの `input.steering_mode` に従います。デフォルトでは即時に中断するか協調的に引き継ぎ、`queued` では次に安全に入力を取り込める時点まで待ちます。`/cancel` は新しい入力までツール完了による自動再開も抑止します。個別のツールをキャンセルする操作とは別です。

### Model と Environment の選択

| コマンド                               | 実行中 | 用途                                                                                       |
| -------------------------------------- | ------ | ------------------------------------------------------------------------------------------ |
| `/agent [agent-id]`                    | 不可   | Model、指示、ツールを含む Agent を選択します                                               |
| `/model [model-id\|default\|defaults]` | 不可   | Model を上書きする、デフォルトに戻す、メディア理解のグローバル設定を変更する場合に使います |
| `/fast [on\|off\|ultrafast\|reset]`    | 不可   | セッション限定の Fast / Ultrafast の設定を選びます                                         |
| `/pro [on\|off\|reset]`                | 不可   | Pro / Standard の推論を選択するか、Model の設定を継承します                                |
| `/thinking [level]`                    | 不可   | Model が対応する推論の強度を選びます                                                       |
| `/environment [mode]`                  | 不可   | 次のターン以降のローカル実行環境を変更します                                               |
| `/import`                              | 不可   | 外部のサブエージェントをプレビューし、必要なら親の設定を継承して有効にします               |
| `/config`                              | 不可   | 設定ファイルの場所を確認します                                                             |

`/model` で上書きした Model は Project に記憶されます。`default` は現在のセッションの上書きと Project に記憶された選択を解除します。`defaults` は保存・キャンセルを選べるメディア理解のグローバル設定画面を開きます。Fast の選択はセッション限定です。

`/thinking` で指定・補完できる値は、選択した Model によって決まります。`default` は構成済みの設定を引き継ぎます。アダプターによって `off`、`minimal`、`low`、`medium`、`high`、`xhigh`、`max` などを明示的に指定できます。不明なモデルには、理由とともに `default` のみが提示されます。未対応のレベルは拒否されます。

対応している環境では `/environment` に `full-control`、`envd`、`desktop`、`sandbox` を指定できます。`envd` と `desktop` はランタイムを準備してから現在のスレッドの次のターンで使うプロファイルを更新し、グローバルの新規会話のデフォルトは変えません。準備に失敗した場合は従来の選択を保持します。

### 状態と表示

| コマンド                                                                    | 実行中 | 用途                                                                                                    |
| --------------------------------------------------------------------------- | ------ | ------------------------------------------------------------------------------------------------------- |
| `/help [command]`、`/?`                                                     | 可     | ヘルプとショートカットを表示します                                                                      |
| `/mode [concise\|detailed]`                                                 | 可     | TUI の表示の詳しさ（`concise` または `detailed`）を切り替えます                                         |
| `/theme [auto\|dark\|light]`                                                | 可     | TUI のテーマを変えます                                                                                  |
| `/mouse [on\|off]`                                                          | 可     | ホイール入力の取り込みを切り替えます。`off` の場合はネイティブのテキスト選択とコピーが使えます          |
| `/status`                                                                   | 可     | Model、コンテキスト、Environment、サブスクリプションの使用量を確認します                                |
| `/ps`                                                                       | 可     | 観測したプロセスと最後に報告された状態を確認します                                                      |
| `/executions [offset\|cancel execution-id]`                                 | 可     | 保持中のツール実行をページ単位で確認するか、キャンセルを要求します                                      |
| `/questions [list\|answer execution-id answers-json\|dismiss execution-id]` | 可     | 非同期の質問カードや選択画面を開きます。サブコマンドで一覧表示、回答、却下を行います                    |
| `/subagents [execution-id\|next]`                                           | 可     | 子の実行と保持済みの出力を確認します                                                                    |
| `/usage [all\|root\|subagents\|details\|subscription\|accounts\|reset]`     | 可     | スレッドの使用量、サブスクリプションの上限、アカウント、確認済みの Codex リセットクレジットを確認します |

**F3** または **Alt+Q** で、引数なしの `/questions` と同じ質問画面を、Run の実行中でも開けます。`/questions list` は実行 ID とコピー可能な回答コマンドを出力します。例えば `/questions answer exec-id ["Option label",["First choice","Second choice"]]` は、単一選択の質問に続く複数選択の質問に回答します。`/questions dismiss exec-id` は Agent を再開せずにリクエストを閉じます。

`/usage details` は Run ごとの内訳を追加します。`all`、`root`、`subagents` で使用量の集計範囲を選びます。サブスクリプションの上限は、スレッドのトークン数や費用の合計とは別です。`/executions` は結果を消費せずにプロセス内の状態を読み取ります。`cancel execution-id` は保持されている実行のキャンセルを要求します。[ツール実行の操作](webui.md#tool-executions-and-immediate-steering)を参照してください。

## 影響の大きい操作と制約

| 操作                                 | 使用前に確認すること                                                                                                       |
| ------------------------------------ | -------------------------------------------------------------------------------------------------------------------------- |
| `plugin uninstall`                   | ローカルでのプラグインの編集はバックアップしてください。削除は即時です                                                     |
| `auth key delete --yes`              | 参照を確認してください。このフラグは確認をスキップします                                                                   |
| `update`、`envd update`              | 追加確認なしでインストールが進みます。更新通知が表示されたら `a13n-harness-ui update` で新しいリリースをインストールします |
| `import subagents --apply`           | 先にプレビューを確認してください。インポートするファイルを書き込みます                                                     |
| `run`                                | 常に無人で実行します。保留中の選択は対話型インターフェースで対応してください                                               |
| `webui --dangerous-skip-permissions` | 無効になるのは WebUI の HTTP 認証だけです。Agent のツール権限は引き続き確認されます                                        |

## 用途別のガイド

- [セットアップ](setup.md)：Model を接続し、最初のプロンプトを送ります。
- [設定](configuration.md)：ファイルを探し、リソースを編集して、変更を検証します。
- [Model と認証](models-and-authentication.md)：ルートを選び、認証情報を管理します。
- [MCP](mcp.md) と[スキル・Content Plugin](skills-and-content-plugins.md)：連携機能を追加します。
- [TUI の使い方](everyday-use.md)：入力を書き、履歴を確認し、判断が必要な項目に対応します。
- [Agent Client Protocol](agent-client-protocol.md)：Zed、JetBrains、ヘッドレスの ACP v1 クライアントを stdio 経由で接続します。
- [自動化とトラブルシューティング](automation-and-troubleshooting.md)：結果を確認し、失敗を診断して、保存した作業を再開します。
