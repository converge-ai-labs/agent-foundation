---
title: スキルと Content Plugin
description: 再利用可能な手順をスキルにまとめて Agent を拡張し、サブエージェントやワークフローを Git ベースの Content Plugin でチームに配布します。
---

\*\*スキル（Skill）\*\*は、再利用できる手順を `SKILL.md` という指示ファイルを含むディレクトリにまとめたものです。スキルは必要になったときに読み込まれます。モデルはまずカタログの短い説明を参照し、該当するタスクが来たときに `SKILL.md` の全文を読みます。

**Content Plugin** を使うと、複数のスキルと専門的なサブエージェントを、バージョン管理された Git リポジトリにまとめられます。チームのメンバーはコマンド一つでインストールできます。

## スキルを有効にする

`agents/` ディレクトリにある使用中の Agent の YAML 設定に `skills` Capability が登録されていることを確認します。

```yaml title="agents/default.yaml"
capabilities:
  - capability: dynamic_environment
  - capability: skills
    configuration:
      roots: []  # Automatically discover from project and user directories
```

設定を検証します。

```bash
a13n-harness-ui config validate
```

TUI（`a13n-harness-ui`）を起動します。入力欄で `$` を入力してスキル選択を開くか、スキル名を直接指定します。

```text
Use $harness-ui-configuration to review how Model configuration files are structured.
```

実行が始まると、Agent はスキルカタログを確認し、ファイルツールで選択されたスキルの `SKILL.md` の全文を読み、その手順に沿って進めます。

### 最初のスキルを作る

カスタムスキルに必要なのは、ディレクトリと Markdown ファイルだけです。ホスト上に `~/.agents/skills/change-summary/SKILL.md` を作成します。

```markdown title="~/.agents/skills/change-summary/SKILL.md"
---
name: change-summary
description: Summarize code changes and git commits cleanly for pull request reviews.
---

When asked to summarize code changes, structure your output into three distinct sections:

1. **Architectural Intent**: High-level summary of what changed and why.
2. **Key Modifications**: Grouped bullet points covering altered modules and interfaces.
3. **Validation & Risks**: List of tests executed, edge cases considered, and potential regressions.

Ask clarifying questions if git diff context is incomplete rather than assuming behavior.
```

TUI で新しい Run を開始し、`$change-summary` と入力して Git の差分を渡します。Agent はカスタムの指示を参照し、回答を組み立てます。

特定のリポジトリだけでスキルを使うなら、`<project-root>/.agents/skills/change-summary/SKILL.md` に置きます。

## Content Plugin をインストールする

Content Plugin は、複数のスキルと Markdown で定義したサブエージェントを Git リポジトリにまとめたものです。

1. 有効なプラグインマニフェストを含む Git リポジトリを用意します。
2. CLI からプラグインをインストールします。

```bash
a13n-harness-ui plugin install https://github.com/example-org/team-agent-plugins.git
```

プラグインの開発中にローカルのディレクトリからインストールする場合は、ファイルシステムのパスを指定します。

```bash
a13n-harness-ui plugin install /path/to/my-plugin-repo
```

インストールを確認します。

```bash
a13n-harness-ui plugin list --format json
```

プラグインのスキルは、インストール後すぐに TUI と WebUI の `$` の補完メニューに表示されます。

## プラグインのサブエージェントを使う

Content Plugin は、セキュリティ監査、ドキュメント執筆、コードレビューなど、専門的なサブエージェントを Markdown で提供できます。メインの Agent に追加するには、その Agent の YAML でサブエージェントの ID を参照します。

```yaml title="agents/default.yaml"
subagents:
  - markdown: subagent-security-reviewer
```

`a13n-harness-ui config validate` で検証します。メインの Agent から、そのサブエージェントに専門的なタスクを委任できます。

## Content Plugin を削除する

プラグインをアンインストールし、ローカル環境にインストールしたファイルを削除します。

```bash
a13n-harness-ui plugin uninstall plugin-review
```

`a13n-harness-ui plugin list` にプラグインが表示されなくなったことを確認してください。

## Content Plugin のリポジトリを作る

配布用の Content Plugin リポジトリは、次の手順で用意します。

1. Git リポジトリのルートに `.agents/plugins/marketplace.yaml` を作成します。

```yaml title=".agents/plugins/marketplace.yaml"
schema_version: "1"
name: Team Workflows
plugins:
  - path: ./plugins/engineering
```

2. `plugins/engineering/.a13n-plugin/plugin.yaml` にプラグインマニフェストを作成します。

```yaml title="plugins/engineering/.a13n-plugin/plugin.yaml"
schema_version: "1"
kind: content_plugin
id: plugin-engineering-tools
name: Engineering Workflows
version: "1.0.0"
description: Standardized engineering review skills and specialized auditor subagents.
skills: ./skills
subagents: ./subagents
```

3. `plugins/engineering/skills/` 以下にスキルのディレクトリ（例：`skills/change-summary/SKILL.md`）、`plugins/engineering/subagents/` 以下にサブエージェントの Markdown ファイルを置きます。

これらのファイルを Git にコミットして、リポジトリの URL をチームに共有します。

### マーケットプレイスのフィールド

| フィールド       | 説明                                   | 要件                            |
| :--------------- | :------------------------------------- | :------------------------------ |
| `schema_version` | マニフェスト形式のバージョン           | `"1"` を指定                    |
| `name`           | マーケットプレイスのコレクション名     | 1〜256 文字                     |
| `plugins`        | 含まれるプラグインを指す相対パスの配列 | プラグインのパスを 1 つ以上指定 |

### マニフェストのフィールド

| フィールド       | 説明                                                        | 要件                                             |
| :--------------- | :---------------------------------------------------------- | :----------------------------------------------- |
| `schema_version` | プラグインマニフェストの形式バージョン                      | `"1"` を指定                                     |
| `kind`           | プラグインの種別                                            | `content_plugin` を指定                          |
| `id`             | 英数字とハイフンを使った一意の ID                           | 小文字の文字列（例：`plugin-engineering-tools`） |
| `name`           | UI メニューの表示名                                         | 1〜256 文字                                      |
| `version`        | セマンティックバージョンの文字列                            | 例：`"1.0.0"`                                    |
| `description`    | 追加される機能の概要                                        | 1〜4096 文字                                     |
| `skills`         | スキルを含むディレクトリへの相対パス                        | サブエージェントがあれば省略可                   |
| `subagents`      | サブエージェントの `.md` 定義を含むディレクトリへの相対パス | スキルがあれば省略可                             |

## 自動検出の対象と優先順位

同名のスキルがある場合、Harness UI は次の順序で選びます。

1. `capabilities.skills.configuration.roots` に明示したパス（最優先）。
2. Project の作業ディレクトリ：`<project-root>/.agents/skills/`。
3. インストール済みの Content Plugin（登録順）。
4. ユーザー共通のスキル：`~/.agents/skills/`。
5. システム組み込みの設定スキル（最も低い優先度）。

この順序により、Project 内ではリポジトリ固有の手順がユーザー共通やシステムのデフォルトよりも優先されます。

## スキルのルートを明示する

標準の場所とは別のスキルディレクトリをマウントするには、Agent の Capability 設定に絶対パスを指定します。

```yaml
capabilities:
  - capability: skills
    configuration:
      roots:
        - /shared/enterprise/team-skills
```

Harness UI は実行時にディレクトリを索引化し、そのスキルをカタログに追加します。

## 組み込みの設定スキル

Harness UI は `harness-ui-configuration` という組み込みスキルを提供します。Agent は外部の Web に接続せず、ドキュメントと設定の索引を参照できます。

モデルプロバイダーの接続、YAML の編集、実行ポリシーの調整方法などを Agent に確認させるには、`$harness-ui-configuration` と入力します。Agent は使用中のリリースに対応するマニュアルを参照します。

## ユーザーとプラグインのファイルマウント

スキルを有効にすると、Harness UI は `~/.agents/skills` を専用の読み取り専用マウントで Agent に公開します。ホームディレクトリ全体へのアクセスを許可せず、スキルの指示だけを読み取れるようにします。インストール済みの Content Plugin も同様に、隔離された読み取り専用のマウントに割り当てられます。

## スキルが見つからない場合

カスタムスキルが補完メニューに表示されない場合は、次を確認します。

1. **Capability：** 使用中の Agent の YAML に `capability: skills` が宣言されていることを確認します。
2. **YAML：** `a13n-harness-ui config validate` を実行して、構文エラーを確認します。
3. **ディレクトリ構成：** ファイル名が大文字の `SKILL.md` で、名前付きディレクトリの中（例：`my-skill/SKILL.md`）にあることを確認します。
4. **優先順位：** 同名の別のスキルが選ばれる場合は、上記の優先順位でどのディレクトリが先になるかを確認します。
