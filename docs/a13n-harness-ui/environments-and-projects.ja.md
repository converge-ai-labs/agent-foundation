---
title: Environment と Project
description: 複数のルートを持つ Project を構成し、Full Control と Envd の OS サンドボックスを切り替え、リモートの Envd デバイスを Harness UI に接続します。
---

**Environment** は、Agent がファイルを読み、コマンドを実行する場所を決めます。**Project** は会話をまとめ、既定の作業ディレクトリと設定を提供します。

## Environment を選ぶ

プロジェクトのディレクトリで、どちらかの実行モードを選んで Harness UI を起動します。

```console tab="Full Control"
a13n-harness-ui --environment-mode full-control
```

```console tab="Sandbox"
a13n-harness-ui --environment-mode sandbox
```

- 次のターンからモードを変更するには、TUI の `/environment` または WebUI の入力欄にある **Environments** を使います。
- カスタムプロファイルを使うには `--environment-profile <id>` を指定します。ID は `a13n-harness-ui environment list --format json` で確認できます。

## 実行権限

| 組み込みプロファイル  | ランタイムと権限                                                                                        |
| --------------------- | ------------------------------------------------------------------------------------------------------- |
| `environment-native`  | ホストのユーザーアカウントで直接実行します（Envd デーモンは不要）                                       |
| `environment-envd`    | ローカルの Envd 経由で Full Control を使います（Computer Use は無効）                                   |
| `environment-desktop` | ローカルの Envd 経由で Full Control を使います（Computer Use は有効）                                   |
| `environment-sandbox` | Envd がファイルシステムとプロセスを OS のサンドボックスに隔離します（ネットワークはホストの設定を継承） |

- **Full Control** は、ターミナルの `PATH`、エクスポートした変数、アカウントの権限を引き継ぎます。通常のローカル Thread では、ファイルツールとシェルの初期作業ディレクトリに絶対パスや `..` を指定でき、Project がない場合も Thread の一時ディレクトリからアカウント権限の範囲内でアクセスできます。明示的な読み取りではシンボリックリンクをたどります。まず作業ディレクトリを使い、タスクの範囲を守ってください。シェルを無効にしたり、コマンドを承認制にしたりしても、ファイルツールがアクセスできるパスは制限されません。ファイルシステムへのアクセスを強制的に制限するには Sandbox を選択してください。
- **Sandbox** では、書き込み先を Project のルートとスレッドの `tmp/` に限定します。Linux と macOS では読み取りも制限します。Windows（試験運用の MXC）では書き込みを制限し、ローカルディスクは広い範囲で読み取れます。Sandbox に障害が発生した場合はエラーを返し、Full Control に自動で切り替わることはありません。OS ごとの隔離範囲は [Envd の隔離](../a13n-envd/isolation.md)を参照してください。

### ローカルの Envd を管理する

Sandbox とローカルの Computer Use に必要な管理対象の Envd バイナリは、**Settings → Environments → Local runtime** または CLI からインストール、起動、状態確認、停止ができます。

```console
a13n-harness-ui environment status
a13n-harness-ui environment check --profile environment-envd
a13n-harness-ui environment configure --profile environment-envd
```

ローカルの Computer Use を有効にするには、**Settings → Environments** で **Desktop capability** をオンにし、Harness UI を再起動して、ホストで **Check permissions** を実行してください。

## Project ファイルのリファレンス

複数のディレクトリを持つ Project や、再利用するデフォルト設定を用意する場合は、ルート設定ファイルと同じディレクトリに `projects/work.yaml` を保存します。

```yaml title="projects/work.yaml"
schema_version: "1"
kind: project
id: project-work
name: Work
position: 0
roots:
  - path: /absolute/path/to/code
  - path: /absolute/path/to/notes
```

`a13n-harness-ui config validate` で検証してください。最初のルートは TUI の起動ディレクトリと、デフォルトの作業ディレクトリになります。

### 新しい会話のデフォルト

Project ファイルに `defaults` ブロックを追加するか、WebUI の **Project settings** を編集します。

```yaml
defaults:
  agent: agent-reviewer
  environment_profile: environment-native
  harness_plugins: []
  environment_run_extensions: []
  mcp_servers: []
```

新しい会話では、起動時や UI での明示的な選択、Project のデフォルト、Agent のデフォルト、ルート YAML のデフォルトの順に優先されます。**Apply Project defaults** をクリックした場合のみ、既存の会話に保存された選択を Project のデフォルトで上書きします。

## Device をバインドする

Envd 経由で別のコンピューターを接続すると、Agent がリモートのファイルを扱い、コマンドを実行できます。

### Envd を接続して承認する

1. リモートのコンピューターで実行します。

```console
a13n-envd connect https://your-webui-host.example.com --host work
```

2. 表示された承認 URL を WebUI で開いて、確認コードを承認します。
3. **Project settings → Environments** または **Conversation details → Configuration** で、承認済みの Device を追加し、作業ディレクトリと許可する操作を設定します。

リモート作業中も通常どおりスリープさせるには、コマンドに `--keep-awake off` を追加します。詳しくは[リモート作業中の自動スリープ](../a13n-envd/configuration.md#idle-sleep-during-remote-work)を参照してください。

HTTP やリバース WebSocket の Device を手動で定義するには、`devices/*.yaml` ファイルに認証情報への参照を記述します。トークンの値は直接記述しないでください。

Device がオフラインになっても、その Device のオプションのスキルやコンテキストを使わずにチャットを続けられます。ファイルやコマンドを使うリクエストの送信先は引き続きその Device です。再び使うには、Device を再接続してからメッセージを送ります。

同じ Device が設定を変えずに再起動した場合、次にその Device を使うターンで新しいセッションが開き、チャットに通知が表示されます。以前のコマンドは自動で再実行されません。再試行する前に、元のコマンドの実行結果を確認してください。

### Device の接続を取り消す

**Settings → Environments → Devices** で **Revoke** をクリックすると、Device の認証情報が直ちに無効になり、新しい接続を受け付けなくなります。ローカル設定を削除する操作では、保存済みの項目だけを削除し、リモートのファイルは変更しません。

## カスタムの Environment プロファイル

クラウドのサンドボックスプロバイダー（Docker、E2B、Modal、Daytona、Vercel、Sprites）や独自の Envd エグレス・隔離ポリシーを使うには、`environment_profiles/*.yaml` に `schema_version: "1"`、`kind: environment_profile`、`id`、`name` を指定してカスタムプロファイルを作成します。プロバイダーごとの設定例は [Environment の概要](../environments/index.md)を参照してください。
