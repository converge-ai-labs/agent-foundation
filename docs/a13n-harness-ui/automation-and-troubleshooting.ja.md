---
title: 自動化とトラブルシューティング
description: CI やシェルスクリプトから Agent のタスクを非対話で一回実行し、診断ログの確認、アップグレード、中断したスレッドの復旧を行います。
---

CI ジョブやスクリプトで一回だけ非対話で実行するには、`a13n-harness-ui run` を使います。中断した作業を再実行する前に、操作の状態と保存済みのチェックポイントを確認してください。

## 自動化と診断

[セットアップ](setup.md)後、対象の Project ディレクトリで非対話のタスクを実行します。グローバルフラグはサブコマンドの前に置きます。

```console
# Print final text answer
a13n-harness-ui run "Review the current diff"

# Emit structured JSON operation receipt (exit 0 = completed, nonzero = failed/suspended)
a13n-harness-ui run "Review the current diff" --format json

# Continue a saved Thread or force Sandbox mode
a13n-harness-ui run "Summarize the next step" --resume thread-id --format json
a13n-harness-ui --environment-mode sandbox run "Inspect the repository"
```

一回限りの実行は常に無人で進みます。外部入力や事前承認が必要なツールは表示されません。シェルレビューなど、引数に応じたチェックは引き続き行われ、承認が必要な呼び出しは Run を一時停止せずに失敗します。`run --resume` はスレッドに保存された Project とルートを維持します。未回答の選択が保存されていて Run を開始できない場合は、対話型ターミナルで `a13n-harness-ui --resume thread-id` を実行して回答してください。

| 症状                                           | 対処                                                                                                                    |
| ---------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| 設定の編集が反映されない                       | `a13n-harness-ui config validate` と `config show` を実行します。無効な編集があった場合は、直前の設定が引き続き有効です |
| Agent が起動しない                             | Model の ID、Capability のキー、サブエージェントの登録 ID、カスタムと組み込みのサブエージェント名の重複を確認します     |
| Sandbox の準備に失敗する                       | `a13n-harness-ui doctor` を実行し、表示された前提条件を満たしてください                                                 |
| 送信が拒否された、または下書きが閉じられた     | `/recover` で一時保存された入力を復元し、報告された問題を解消してから再送信します                                       |
| `[System] Retrying model request…`             | プロバイダーの一時的な障害です。完了済みのツールを再実行せず、ターンあたり最大 5 回試行します                           |
| ソースのチェックアウトでインポートエラーが出る | Git ブランチを切り替えた後は `make sync` または `make a13n-harness-ui` を実行します                                     |

エディターや別のプログラムから会話を操作するには [ACP](agent-client-protocol.md) を使います。

OTLP テレメトリーは[トレース](observation.md)、サーバー再起動後の復旧は [WebUI](webui.md)、CLI の詳しい構文は[コマンドリファレンス](command-reference.md)を参照してください。

## ログ・更新・終了

### 診断レポートとチェックポイントからの復旧

1. **ログとクラッシュレポート：** 予期しない障害が起きると、システムの一時ディレクトリに `a13n-harness-ui-error-*.json` が書き込まれます。共有前に内容を確認してください。データは自動アップロードされません。対話型のログは `<data-root>/logs/terminal.log` に保存され、5 MiB でローテーションし、バックアップを 3 世代保持します。Run ID で照合できます。
2. **終了やクラッシュ後に再開する：** 表示された `a13n-harness-ui --resume <thread-id>` コマンドでスレッドを開き直し、`/status` と `/history` を確認します。完了したツールの結果は保持されます。応答がなく再試行可能な呼び出しには [`tool_recovery="declared"`](../a13n-harness/state-and-resume.md#resume-unanswered-tool-calls) が適用され、権限が改めてチェックされます。

### Harness UI と Envd ランタイムを更新する

`uv tool` でインストールしたアプリをアップグレードする前に、実行中の TUI と WebUI を終了してください。

```console
a13n-harness-ui update
```

Linux の ZFS にあるツールディレクトリをアップグレードする際に uv が `Failed to clone` を返した場合は、コピーモードを使ってください。空白でない `UV_LINK_MODE` を指定していなければ、`a13n-harness-ui update` は自動的にコピーモードを選びます。スクリプトや旧バージョンで引き続きエラーが出る場合は、コピーモードを指定して uv を直接実行します。

```bash
UV_LINK_MODE=copy uv tool upgrade a13n-harness-ui
```

WebUI の **Settings → Diagnostics → About** で、インストール済みのバージョン、利用可能なリリース、該当するセキュリティアドバイザリを確認できます。ターミナルでは利用可能なリリースが System 通知に表示されます。Harness UI をインストールしたパッケージマネージャーで更新してください。

一度だけ通知の確認を省略するには、`webui` サブコマンドの前、またはターミナルの起動時に `--no-update-check` を指定します。両方で確認を無効にするには、`a13n-harness-ui.yaml` に次を設定します。

```yaml title="a13n-harness-ui.yaml"
process:
  update_check: false
```

ターミナルの通知だけを無効にするには `process.terminal_update_check: false` を指定してください。

Sandbox に対応する `a13n-envd` バイナリの確認・取得や、単独で動作するデーモンの更新を行う前に、同じデータルートを使っているインスタンスを停止します。

```console
a13n-harness-ui envd update --check
a13n-harness-ui envd update
a13n-harness-ui envd update --executable /absolute/path/to/a13n-envd
```

macOS でバイナリの更新後に画面収録やアクセシビリティの権限を再承認する必要がある場合は、[macOS の権限を復元する](../a13n-envd/computer-use.md#restore-macos-permissions-after-an-upgrade)を参照してください。
