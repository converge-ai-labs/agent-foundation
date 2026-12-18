---
title: WebUI の使い方
description: ブラウザーの会話ワークスペースで Agent と共同作業し、ファイルや Git の差分を確認します。組み込みターミナルやコーディネーターのワーカーも利用できます。
---

WebUI は、ブラウザーで使う Harness UI のワークベンチです。TUI と同じ App と保存済みの会話を共有し、Project の操作、ファイルや差分のレビュー、組み込みターミナル、ホストブラウザーの制御、共同作業の機能を提供します。

| やりたいこと                                       | 参照先                                                                                                                 |
| -------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| 最初の応答を得る                                   | [サーバーを起動する](#start-the-server)                                                                                |
| Agent・Model・作業ディレクトリを変える             | [Agent と Model の設定](#agent-and-model-settings)                                                                     |
| 実行中に指示を出す、保留中の選択に回答する         | [追加指示](#tool-executions-and-immediate-steering)と[保留中の選択](#pending-questions-approvals-and-external-results) |
| Agent とファイルや差分をレビューする               | [Files と Changes](#read-and-capture-host-files-and-git-changes)                                                       |
| Agent にブラウザーを使わせる、ページに注釈を付ける | [ホストブラウザー](host-browser.md#browse-on-the-host)                                                                 |
| 共同作業者を招待する、ワーカーを調整する           | [共有](#share-a-thread-or-project)と[コーディネーター](#work-with-a-coordinator)                                       |
| リモートやプロキシの背後で WebUI を動かす          | [WebUI の運用と再起動](running-webui.md)                                                                               |

## サーバーを起動する

[インストールガイド](installation.md)に従って Harness UI をインストールしてから、次を実行します。

```bash
a13n-harness-ui webui
```

1. **WebUI ready** が表示されるまで待ち（既定のアドレスは `http://127.0.0.1:8765`）、出力されたログインリンクを開きます。
2. 初回はセットアップウィザードで Model を接続し、**Full Control** か **Sandbox** を選び、**Save and start chatting** をクリックします。
3. 短いテストプロンプトを送り、モデルから応答が返ることを確認します。

ポートを変えたり、ホストのネイティブ機能（**Files**、**Changes**、**Terminal**、**Browser**）を無効にしたりする場合は、以下を使います。

```bash
a13n-harness-ui webui --host 127.0.0.1 --port 9000
a13n-harness-ui webui --no-share-computer
```

```mermaid
flowchart TB
    Browser -->|Files, Changes, Terminal| Host[WebUI server account]
    Browser -->|Send prompt| App[HarnessUiApp]
    App --> Agent[Agent Run]
    Agent --> Environment[Selected Environment or Device]

    class Browser app
    class App,Agent a13n
```

インスタンスのログインキーは、ワークベンチとホストへの全アクセスを許可します。ゲストには[共有リンク](#share-a-thread-or-project)を渡してください。管理されたユーザー ID とロールに基づくアクセス制御（RBAC）が必要な場合は [Service](../a13n-service/index.md) を利用できます。

## Project を整理して会話で作業する

サイドバーのメニューで、ディレクトリごとにまとめた **Projects** と、Project をまたいで時系列で並ぶ **Conversations**（**Recent**）を切り替えます。

1. **Add project** をクリックし、Project に名前を付けてサーバー上のディレクトリを一つ以上割り当てます。
2. **Home** または Project の **+** ボタンをクリックして、新しいチャットを始めます。Project なしでもチャットを始められます。
3. **Agent & Model settings** を確認し、プロンプトを書いて **Send** を押します。

### 会話でよく使う操作

サイドバーの会話を右クリックするか、三点メニューを開くと、同じ操作を選べます。アーカイブ済みチャットの一覧では、対象のチャットの横に復元・削除の操作が表示されます。

| 操作                                           | 手順                                                                                                           |
| ---------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| 送信・改行                                     | デフォルトでは `Enter` で送信し、`Shift+Enter` で改行します                                                    |
| ファイルを添付する                             | 入力欄からファイル選択、貼り付け、ドラッグ＆ドロップで追加します                                               |
| チャットを検索する                             | **Search** をクリックするか `Cmd/Ctrl+F` を押します                                                            |
| 名前を変更・スターを付与・アーカイブ・削除する | 会話の **…** メニューを開きます。**Delete chat** は完全削除です。作業中なら先に停止してください                |
| フォークする・分岐する                         | **… → Fork conversation** を選ぶか、応答にカーソルを合わせて **Branch in new chat** を選びます                 |
| 送信済みのメッセージを編集する                 | 入力メッセージにカーソルを合わせて **Edit message** を選びます。チェックマークを選ぶと同じチャットに再送します |
| 履歴を移動する                                 | 左側の入力一覧から過去のターンへ移動し、**Execution details** を展開してツール呼び出しを確認します             |
| 使用量と費用を確認する                         | 会話の使用量を開き、モデル別のトークン合計と米ドル建ての推定費用を確認します                                   |

編集すると、選択したメッセージとそれ以降の内容が置き換わります。編集時に既存の添付を残すか削除できます。実行中の Run がある場合、**Stop & send** は Run を止めてから差し替えたメッセージを送信します。`Escape` を押すと Run に影響を与えずに編集を取り消せます。

送信に `Ctrl+Enter`（Apple デバイスでは `⌘+Enter`）を使うには、**Settings → Chats → Chat input** で **Send messages with** を変更して保存します。この設定はインスタンスの `webui.send_shortcut` に保存され、ブラウザー間で適用されます。このモードでは `Enter` と `Shift+Enter` のどちらでも改行します。タッチ操作が主体のデバイスでは、どちらのモードでも画面上の Enter キーで改行します。

新しいタスクの開始前に長い履歴の要約を Agent に検討させるには、**Settings → Chats → Context & follow-ups** で **Suggest summarizing before a new task** をオンにします。**New-task summary threshold (%)** のデフォルトは Model のコンテキストウィンドウの 50% です。必要に応じて調整して保存します。ネイティブのチャットや待機中のコーディネーターのワーカーが新しい Run を始める場合や、再開の連携を通じて既存のサブエージェントに新しい作業を割り当てる場合に通知が表示されることがあります。Run の途中で追加指示を送る場合はこの通知を省略します。

このインスタンス設定は初期状態で無効です。YAML の `webui.new_run_summary_reminder` に `{ enabled: true, threshold: 0.75 }` を指定すると 75% で有効になります。[Agent ごとにしきい値を上書き](extensions-and-mcp.md#context-management)できます。

ワークベンチのキーボードショートカットを変えるには、**Settings → Chats → Keyboard shortcuts** を開き、操作ごとにキーを割り当てて保存します。デフォルトでは `Ctrl+F`（Apple デバイスでは `⌘F`）でチャットを検索し、ターミナルは `` Ctrl+` `` で開閉、`` Ctrl+Shift+` `` でセッションを作成します。他の操作は初期状態では割り当てがありません。**Off** を選ぶと、操作ボタンを隠さずにショートカットだけを無効にします。オーナー用ワークベンチはこの設定をインスタンス設定の `webui.shortcuts` から読み込みます。YAML を直接編集する場合は値 `"off"` に引用符を付けます。

ブラウザーのタブでは、New chat に `Ctrl+Shift+O`（`⌘⇧O`）を選べます。Project 内のチャットを表示中に使うと、同じ Project が選ばれた状態で新しいチャットが開きます。ブラウザーは通常、`Ctrl+N`（`⌘N`）を新しいウィンドウ用に予約しています。このキーを使う場合は、インストール済みアプリのウィンドウまたはデスクトップシェルを使ってください。macOS の `⌘,` も同様です。ブラウザーでは自身の設定を開くために使われます。エディターはその場の検索操作を保持し、ホストブラウザーとターミナルも独自のキーボード入力を維持します。

メッセージと Markdown プレビューでは LaTeX 数式（`$inline$` と `$$display$$`）を表示できます。共有の下書きは再読み込み後も保持され、送信または消去するまでサイドバーの行に鉛筆マークが付きます。

## Agent と Model の設定

入力欄下部に表示されている Model をクリックして **Agent**、**Model**、および **Thinking** や **Fast** など対応する項目を選びます。選択はこのチャットに保存され、次の Run から適用されます。Agent の Model に従う場合は **Agent default**、個別の項目で Model の設定を引き継ぐ場合は **Default** を選びます。Agent や Model を変更すると、保存済みの項目の設定はリセットされます。

**Chat options → Environments** でローカルの実行モードと作業ディレクトリを選びます。**Follow Project** は Project のディレクトリに従います。コーディネーターの管理下にあるワーカーは **Follow Coordinator** を選択できます。**Custom** を選ぶと、このチャット専用のコピーを編集できます。編集後は **Save** を選びます。同じ設定は **Chat Details → Configuration** にも表示されます。Run の実行中に変更できますが、実行中の Run は元の設定を維持します。Model などの ACP ピアの設定は、チャットの待機中に編集できます。

## ツール実行と即時の追加指示

- **Steer：** Agent の実行中に追加の指示を送ります。デフォルト（`input.steering_mode: immediate`）ではモデルの生成を中断するか、対応ツールの待機を解除します。次に安全に入力を取り込める時点まで待つには、[設定](configuration.md#built-in-tools-and-subagents)で `queued` を指定します。
- **Background work：** **Background work → View all** から、保持されている実行中のツールを確認・キャンセルします。
- **Stop：** 実行中の Run をキャンセルし、次のメッセージを送るまで、バックグラウンド作業の完了による自動再開を停止します。

## 保留中の質問・承認・外部の結果

Agent が非同期の質問を出すと、入力欄の上にカードが現れます。選択肢を選ぶか自由に回答を入力して **Send answer** をクリックします。会話を続けたり、複数の質問を切り替えたり、下書きを維持したままカードを折りたたんだりできます。Agent を再起動せずにカードを閉じるには **Dismiss** をクリックします。非同期の質問は再起動後も残り、オーナーだけに表示されます。

質問ごとに Run を一時停止するには、**Settings → Chats** で **Sync (blocking)** を選びます。

保留中の選択や ACP・MCP の入力要求には、会話の最新部分に表示されたカードから回答します。以前のメッセージを読んでいる場合は **Response needed** をクリックすると、会話の末尾に移動してリクエストを確認できます。回答はカードから直接送信します。

| リクエスト       | 対応                                                                      |
| ---------------- | ------------------------------------------------------------------------- |
| 質問             | 選択肢を選ぶか、自由記述の回答を入力します                                |
| ツール実行の承認 | コマンドや引数を確認し、**Approve once** または **Deny** をクリックします |
| 外部の結果       | **Provide a result** に JSON の結果を入力します                           |
| 複数のリクエスト | バッチ内の項目すべてに回答し、**Submit responses** をクリックします       |

### 質問と承認のタイムアウト

実行を止める選択はバッチごとに、サーバー側で一つのカウントダウンを共有します（`tools.interaction_timeout_seconds`、既定値は 120 秒）。期限に達すると承認は拒否され、未回答の質問については妥当な仮定を置いて進めるよう Agent に指示します。

## ホストのファイルと Git の変更を確認・取り込む

Project が割り当てられ、コンピューター共有が有効な場合に使えます。

- **Files：** ディレクトリの参照、Markdown のプレビュー、検索（`Cmd/Ctrl+F`）、ファイルの名前変更・アップロード・削除ができます。行を選び **Add to chat** をクリックすると、その時点の内容を添付できます。
- **Changes：** Git の差分を確認し、選択した差分のまとまりを入力欄に直接添付できます。
- **Terminal：** サーバーのアカウントで動く、共有のネイティブターミナルを開きます。
- **ホストブラウザー：** Agent にブラウザーを操作させたり、一緒にスクリーンショットに注釈を付けたりできます。[ホストブラウザー](host-browser.md#browse-on-the-host)を参照してください。
- **対話型の MCP Apps：** 有効化した [MCP Apps](mcp-apps.md) はツールの結果の横にインラインで表示されます。**Open App** と **Activate interactions** をクリックして使います。

### 独立した Git ワークツリーで作業する

コンピューター共有を有効にして Git プロジェクトを **Full Control** で開いた場合、入力欄の **Chat options** で **Worktree** を有効にしてからタスクを送信できます。Agent はプロジェクトの規約に従い、独立した Git ワークツリーを作成・登録します。既存のチャットでも、ワークツリー、プルリクエスト、Issue、任意の HTTP(S) URL をリンクするよう依頼できます。

チャットのヘッダーにある **Activity** を開くと、**Tasks** や **Notes** と並んで **Worktrees** と **Links** を確認できます。参照がある場合はヘッダーに小さなワークツリーやリンクのアイコンが表示されます。**View all** から専用の補助タブを開くこともできます。ワークツリーのパスを開くには **Changes**、**Files**、**Terminal** を使います。**Unlink** でブックマークを外しても、ディスク上のファイルは残ります。リンクはチャットのフォークや分岐にも引き継がれます。範囲を限定されたゲストにはワークツリーやリンクは表示されません。

## 音声入力

1. **Settings → Chats → Dictation** で **Codex subscription** または音声入力に対応する Model を選び、**Voice input** を有効にします。
2. 入力欄または **Add to chat** のコメントでマイクをクリックし、話し終えたら **Stop** を押します。
3. 確定した文字起こしがカーソル位置に入力されます。自動送信はされません。マイクの使用には `localhost` または HTTPS が必要です。

## Inbox を読む

**Inbox** は会話をまたいで、依頼した成果物、主要なマイルストーン、判断を求める通知を集約します。**Needs you** の項目では、元のチャットを開いて選択式の質問に答えるか、そこで返答します。

1. 会話の検索欄の下にある **Inbox** を開きます。先に **Needs you**、続いて **Updates** が表示されます。
2. 行をクリックしてその場で読むか、**Open in chat** で元のターンに移動します。**Mark as done** を選ぶと対応済みにできます。
3. **Needs you** または **Updates** の横にある二つのアイコンを使うと、一括で処理できます。**Mark all as read** は未読マークだけを消し、項目を **Open** に残します。**Mark all as done** はセクション全体を **Done** に移します。どちらもまだ読み込んでいない項目を含みます。
4. チャット内では、**Sent to Inbox** カードの封筒とチェックマークを使って、会話を離れずに既読や Done の状態を切り替えられます。Done のカードを再度開くには **Move back to Open** を使います。

デフォルトでは、フォーカスのあるチャットで最新の保存済み出力を表示したとき、メッセージを送ったとき、選択に回答したときに、それ以前の Inbox 項目が既読になります。自動既読を無効にするには **Settings → Chats → Inbox → Automatically mark Inbox items as read in chats** をオフ（`inbox.auto_mark_read: false`）にします。項目を直接開けば、その項目は引き続き既読になります。別の **Let agents post to Inbox** スイッチ（`inbox.enabled`）は、新しい Run による投稿を制御します。

## スレッドや Project を共有する

1. スレッドまたは Project のメニューから **Share** をクリックし、範囲を **Thread** または **Project** から選びます。
2. **View only** または **Send messages** を選び、有効期限（1 時間、1 日、7 日）を設定します。
3. **Create link** と **Copy link** をクリックします。シークレットの表示は一度だけです。リンクは **Manage links** で管理・失効できます。

> [!IMPORTANT]
> **Send messages** のリンクは、信頼できる共同作業者にだけ渡してください。共同作業者のプロンプトは、Agent に設定したツールと Environment の権限で実行されます。ゲストは設定を変更したり、ツールを承認したり、ネイティブの Files や Terminal を使ったりすることはできません。

## コーディネーターと作業する

コーディネーター（Coordinator）は作業を計画し、独立したワーカーのチャットに委任して、その結果を確認します。ワーカーは問題があればコーディネーターに報告します。次の操作が合意済みの範囲を超える場合、コーディネーターは許可するか、範囲を狭めるか、中止するかを確認します。

1. Project を選び、**Chat options** で **Coordinate agents** を有効にして目標を送ります。待機中の Project のチャットを **Make Coordinator** で切り替えることもできます。
2. サイドバーでコーディネーターを展開してワーカーを確認するか、**New worker** をクリックして直接タスクを割り当てます。
3. コーディネーターのメニューの **Pause/Enable automatic follow-up** で、ワーカーの完了時にコーディネーターが自動で起動するかを切り替えます。

新規の Project チャットで最初から **Coordinate agents** を選択するには、**Settings → Chats → New chats → Coordinate agents by default** をオンにして保存します。インスタンスの設定は `webui.coordinator_by_default` で、既定では無効です。最初のメッセージを送る前なら **Coordinate agents** をオフに戻せます。

## Agent 間の共同作業

Agent は役割の範囲内で関連するチャットを調べ、新しい作業を開始し、既存の会話にメッセージを送れます。

| ツール                | 作成または操作する対象                                            | 呼び出せる Agent                             |
| --------------------- | ----------------------------------------------------------------- | -------------------------------------------- |
| `create_thread`       | 新規の独立したルートチャット                                      | 通常のルートと Bot                           |
| `create_worker`       | コーディネーターの Project 内にある、その管理下のワーカーチャット | コーディネーターのみ                         |
| `spawn_subagent`      | 現在の会話内の子の実行                                            | 動的なサブエージェントが有効なルートチャット |
| `send_thread_message` | 既存のチャットにフォローアップや追加指示を送る                    | 共同作業の範囲内で許可されたルート           |

作成ポリシーは **Settings → Agents** で調整します。

- **New chats & workers：** 設定済みの Agent をすべて許可するか、特定の Agent を選ぶか、Agent による作成を無効にします。手動でのチャット作成には影響しません。
- **Subagents：** 動的な作成を有効にし、組み込みの役割と同時実行数の上限を設定します。
- **Allowed models：** サブエージェントへの委任、およびチャットやワーカーでの上書きに使える Model を追加します。サブエージェントは常に **Current chat model** を使えます。その星マークを選ぶと、固定のデフォルトを解除できます。

Model や Agent のエディターの **When to use** に適したタスクを記載します。選択したポリシーの行から直接説明を編集することもできます。

## メモリの確認とワークベンチの設定

- **Memory：** 左下のナビゲーションにある **Memory** から、グローバルまたは Project のメモリファイルと自動整理の実行を確認します。設定は **Settings → Memory** で管理します。
- **Settings：** **Settings** では **Agents**、**Models**、**Accounts & API keys**、**Connections**（MCP とプラグイン）、**Environments**、**General**（Live、通知、診断）、設定ファイルを直接扱う **Configuration files** を設定できます。ファイルベースの設定は[設定レシピ](configuration-recipes.md)を参照してください。
- **通知と PWA：** **Settings → Preferences → Notifications** でブラウザーとタスクの通知を有効にし、アプリ内とバックグラウンドの通知対象を **Entire workspace** または **My runs only** から選びます。My runs には、このブラウザープロファイルのすべてのタブから開始した作業が含まれます。別のデバイスでは個別に設定します。ブラウザーのインストールメニューから、WebUI をデスクトップ・モバイルアプリとしてインストールすることもできます。
- **リモートでの運用：** 認証キー、リバースプロキシ、再起動、サーバーログについては [WebUI の運用と再起動](running-webui.md)を参照してください。
