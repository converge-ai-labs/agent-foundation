---
title: スキル
description: 再利用可能な SKILL.md パッケージをアーカイブや GitHub リポジトリから Service のワークスペースにインポートし、エージェントが使うリビジョンを固定します。実行環境への公開方式も選べます。
---

スキルを使うと、再利用できる手順や補助ファイルをエージェントに渡せます。エージェントにはまず短いカタログ項目が表示され、必要に応じて該当する `SKILL.md` を読み込みます。このページでは、ローカルのファイルからリリースノート用のスキルを追加し、エージェントの実行で使うまでを説明します。

スキルのインポートには、ワークスペースの `write` 権限が必要です。インポートしたワークスペースのスキルを読み込むには、[プライマリ環境](environments.md)が必要です。手順で使う[ツール](tools.md)は個別に設定してください。カタログの仕組みと必要に応じた読み込みについては、[Harness のスキル](../a13n-harness/skills.md)を参照してください。

## 組み込みスキル

エージェントに Service の運用手順を渡すには、エージェントの **スキル** セクションで **platform-operations** を選び、リビジョンを保存します。エージェント設定の該当部分は次のとおりです。

```json
{"builtin_skills": ["platform-operations"]}
```

スキルとあわせて、必要な[プラットフォームツール](tools.md#platform-tools)を有効にします。スキルは手順を提供し、ツールセットはその手順を実行する権限を付与します。

`GET /api/v1/builtin-skills` で、リリースに同梱されるスキルの一覧を取得できます。Console でスキルを開くと、`SKILL.md`、リファレンス、デプロイメントのカタログを閲覧でき、ソースのプレビューや ZIP のダウンロードもできます。組み込みスキルはデプロイ時に更新され、ワークスペース ID や独立したリビジョン履歴は持ちません。プラットフォーム向けのパッケージには `schemas/agent-config.json` と `instance/catalog.json` が含まれます。

カスタムコピーや動的に作成されたサブエージェントを含め、すべてのエージェントは、利用が許可されたファイルツールで、ホストの読み取り専用マウント `/platform-skills` と `/platform-instance` から選択済みの組み込みスキルを読み込みます。この読み込みにプライマリ環境は不要です。インポートしたワークスペースのスキルは `skill_sync` でプライマリ環境に同期されます。選択した組み込みスキルとインポート済みスキルの宣言名は、すべて異なっている必要があります。

## パッケージ形式

パッケージ用のディレクトリを作成し、次の内容を `SKILL.md` として保存します。

```markdown title="SKILL.md"
---
name: release-notes
description: Write release notes from a supplied list of merged pull requests.
---

# Release notes

1. Read the supplied pull-request titles and descriptions.
2. Group changes under Features, Fixes, and Maintenance; omit empty groups.
3. Write one concise bullet per change and include its supplied PR number.
4. Ask for missing source details instead of inventing changes or PR numbers.
```

そのディレクトリで Python 3 を使って ZIP を作成します。

```sh
python -m zipfile -c release-notes.zip SKILL.md
```

補助ファイルを同梱し、`SKILL.md` から相対パスで参照できます。`SKILL.md` はアーカイブのルート、またはアーカイブ内に 1 つだけある最上位ディレクトリに置きます。ファイルは UTF-8 で保存し、YAML フロントマターに `name` と `description` を記述してください。

宣言名は、モデルに表示される名前とディレクトリ名に使われます。`release-notes` のように、環境を問わず使える名前を指定してください。UTF-8 で最大 255 バイトとし、パス区切り文字、`.` や `..`、予約済みのデバイス名やファイル名に使えない文字は使用できません。

| パッケージの制限       | 上限        |
| ---------------------- | ----------- |
| ファイル数             | 1000        |
| ファイル 1 件          | 8 MiB       |
| 展開後のパッケージ全体 | 32 MiB      |
| `SKILL.md`             | 256 KiB     |
| 相対パス               | 1024 バイト |

アーカイブ内のファイルは相対パスで格納し、圧縮方式は無圧縮（stored）または deflate にしてください。リンクと暗号化されたエントリは拒否されます。アップロードエンドポイントには `objects.upload_bytes` で指定する別のサイズ上限があり、既定値は 8 MiB です。

## スキルを追加する

1. Console で **スキル → スキルをインポート** を開き、`release-notes.zip` を選びます。公開 GitHub リポジトリのディレクトリからもインポートできます。
2. エージェントの設定を開き、インポートしたスキルを選択してリビジョンを保存します。保存すると、参照先がそのスキルリビジョンに固定されます。
3. [プライマリ環境](environments.md)を指定して会話を始めます。マージ済み PR の説明をいくつか渡し、`release-notes` を使うようエージェントに依頼します。
4. 実行の詳細を確認します。エージェントが `SKILL.md` を読み込み、渡した情報をもとに変更を分類してリリースノートを作成していれば成功です。

HTTP 経由で連携する場合は、まず [ZIP をアップロード](files-and-webhooks.md#uploads)し、返された `upload_id` を控えます。`upl_...` をその ID に置き換え、次のリクエストボディを `POST /api/v1/skills` に送信します。

```json
{"source": {"kind": "upload", "upload_id": "upl_..."}}
```

公開リポジトリからインポートする場合は、リポジトリ、参照先、ディレクトリを次のように指定します。

```json
{"source": {"kind": "github", "repository": "owner/repo", "ref": "main", "path": "skills/release-notes"}}
```

Service は認証なしで GitHub から読み込み、解決されたコミットを記録します。`ref` を省略すると既定のブランチ、`path` を省略するとリポジトリのルートが使われます。任意の `commit` を指定する場合は、解決されたコミットと完全に一致する必要があります。一致しなければ、理由が `commit_mismatch` の `409 conflict` が返ります。GitHub への各リクエストには `control.import_timeout` の上限が適用されます。

スキルを作成する前にインポート元を確認するには、同じリクエストボディを `POST /api/v1/skills/validate` に送信します。パッケージは保存されず、検証済みのマニフェスト（名前、説明、ファイル、サイズ、ダイジェスト、解決済みの取得元）が返ります。GitHub を取得元として検証する場合も、呼び出し元のアップロード枠を消費します。

作成したスキルの `id`（`sk_...`）は、URL やエージェント設定に使うため控えておきます。リソース名と説明の既定値にはパッケージのフロントマターが使われますが、表示用に上書きできます。モデルのカタログに表示される名前は、参照先として固定した `SKILL.md` の宣言名で決まります。表示名を変更しても、モデルから見えるスキル名は変わりません。

## リビジョン

手順を更新するには、次のように進めます。

1. パッケージを編集します。リクエストボディに `{source, note?, make_default?}`、`If-Match` ヘッダーにスキルの現在の ETag を指定して、`POST /api/v1/skills/{skill_id}/revisions` からインポートします。
2. 以降の選択で新しいリビジョンを使う場合は、既定の `make_default: true` のままにします。既定のリビジョンを変更せずに追加する場合は `false` に設定します。
3. 使用するスキルリビジョンを選択し、エージェントの新しいリビジョンを保存します。既存のエージェントリビジョンは引き続き、もとのスキルリビジョンを参照します。
4. 同じ小規模なタスクを実行し、新しい手順と結果を確認します。

エージェント設定では、`skills` に `{"skill_id": "sk_...", "revision_id": "rev_..."}` を指定します。`revision_id` を省略すると、保存時点での既定のスキルリビジョンに固定されます。現在の既定リビジョンと同じパッケージを送ると、`201` とともにそのリビジョンが返ります。`make_default` の値にかかわらず、新しいリビジョンは作成されません。

| 操作                                               | API                                                                                                 |
| -------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| リビジョンを新しい順に一覧表示                     | `GET /api/v1/skills/{skill_id}/revisions`                                                           |
| 既定のリビジョンを変更                             | `POST /api/v1/skills/{skill_id}/revisions/{revision_id}/set-default`                                |
| ZIP をダウンロード                                 | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/content`                                     |
| パッケージ内のファイルを 1 件読み込む              | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/files/{path}`                                |
| 表示名、説明、ラベルを編集                         | `PATCH /api/v1/skills/{skill_id}`                                                                   |
| スキルを参照先として固定しているエージェントを検索 | `GET /api/v1/agents?skill_id=sk_...`。特定のリビジョンに絞るには `skill_revision_id` を追加します。 |

スキル一覧は `label`、`q`、`archived`、`source` で絞り込めます。`source` は既定リビジョンの取得元です。スキルをアーカイブすると、新しいエージェントリビジョンで選択できなくなります。既存の固定参照は引き続き有効です。アーカイブを解除すると、再び編集や選択ができます。ワークスペース内の別々のスキルが同じ名前を宣言することはできますが、1 つのエージェントが選択するスキルリビジョンの宣言名は重複できません。

## カタログの表示とレビューを設定する

多数の専門スキルを使うエージェントでは、ツールや CLI に紐づくスキルを初回プロンプトから外し、条件に一致する呼び出しがあったときにレビューチェックポイントを設けることができます。

### Console で設定する

エージェントの **スキル** セクションでは、ツール ID を直接入力せずに、エージェント全体のポリシーとスキルごとのトリガーを管理できます。

1. **プロンプトでの表示とレビュー** を展開し、カタログの表示方法（`各スキルの設定に従う`、`すべてのスキルを表示`、`トリガー付きスキルを非表示`、`すべてのスキルを非表示`）とレビュー時の提示方法（`一時停止して SKILL.md へのリンクを表示`、`一時停止して短い SKILL.md をインライン表示` とその最大サイズ、または `オフ`）を選びます。
2. ワークスペースのスキル、または組み込みスキルの行にある **設定** をクリックし、プロンプトでの表示とトリガールールを上書きします。ルールには `スキルの既定値を使用`、`トリガーを無効化`、`スキルの既定ルールに追加`、`スキルの既定ルールを置き換え` を選べます。
3. **ツール**（単体のツール、ツールセット、接続、または **Tool Search グループ** に設定済みのプロキシグループ）、**コマンド**（実行ファイル名と、任意で完全一致のサブコマンド）、**ファイルパス**（`docs/**`）のいずれかでルールを追加します。

### スキルを CLI コマンドや MCP 接続と組み合わせる

[`SKILL.md` に `expose-in-instructions` と `triggers` を追加](../a13n-harness/skills.md#show-skills-on-demand)すると、CLI コマンド（`- shell: [site-cli, publish]`、`- shell: [site-cli, build]`）やリポジトリ内のパス（`- path: docs/**`）を、別の環境でも使える既定値として定義できます。Service はインポート時に、その既定値を変更不可のスキルリビジョンマニフェストに記録します。

Service では、エージェントに追加した MCP 接続のツールを、ワークスペースの `connection_id` で識別します（MCP サーバーは `mcp/<connection_id>/*`、コネクターは `tool/<connection_id>/*`）。表示プレフィックスや Tool Search のプロキシモードには左右されません。共有する `SKILL.md` パッケージは特定の接続に依存させず、エージェント設定の `skills` エントリに `trigger_override` を指定して、ワークスペースの接続を紐づけます。

```json
{
  "connection_tools": [
    {"connection_id": "conn_01JLINEAR"}
  ],
  "skill_policy": {
    "instruction_catalog": "untriggered",
    "gate_mode": "reject_and_inline",
    "max_inline_bytes": 12000
  },
  "skills": [
    {
      "skill_id": "sk_01JRELEASE",
      "expose_in_instructions": false,
      "trigger_override": {
        "mode": "append",
        "rules": [
          {"kind": "tool", "tool_id": "mcp/conn_01JLINEAR/*"}
        ]
      }
    }
  ]
}
```

`"mode": "append"` を指定すると、パッケージで宣言した CLI とパスのトリガーを維持しつつ、ワークスペースの Linear MCP 接続を追加します。`"inherit"` はパッケージの既定値に従い、`"none"` はこのエージェントのトリガーを無効にします。`"replace"` を使うと、明示したルール一覧で置き換えられます。

関連する複数のツールを 1 つのルールで扱うには、カスタムの Tool Search プロキシグループを定義し、`{"kind": "tool_group", "group": "site-release"}` を使います。環境をまたいで同じグループ名を使う場合は、パッケージ内で `shell` ルールと並べて `- tool_group: site-release` を追加します。対象を絞ったグループなら、1 回の呼び出しで一致するスキルは通常 1〜2 件です。内容の短いスキルが 1 件だけ一致した場合は、インライン表示で追加の読み込みを省けます。同じグループに数十件のスキルを割り当てると、レビュー回数が増え、チェックポイントで提示できる読み込み先の上限を超えることがあります。

各スキルで有効にできるトリガーは最大 128 件です。レビューの調整には `skill_policy.max_blocks_per_skill`（既定値 4）または `skill_policy.max_skills_per_checkpoint`（既定値 8）を使います。どちらも 1〜32 の整数を指定できます。組み込みスキルの場合は、`skill_policy.builtin_overrides` の下で選択したスキル名をキーとして、`expose_in_instructions` と `trigger_override` を設定します。個別の実行では `options.overrides` で `skill_policy` を置き換えられます。レビューチェックポイントはツール実行の承認と実行に先立ち、`executed: false` を伴う `skill_review_required` を返します。エージェントは手順を確認し、呼び出しをやり直すか調整するかを判断できます。

## 実行時の同期

<span id="shared-directories"></span> <span id="isolated-packages"></span> <span id="override-one-run"></span> <span id="publication-and-cleanup"></span>

Service の既定では、エージェント 1 つにつきワークスペースのスキルと組み込みスキルを合わせて 2,048 件まで選択できます。`A13N_CONTROL__MAX_AGENT_SKILLS` でこの上限を 10,000 件まで引き上げられます。初回プロンプトを短く保つには、`instruction_catalog: "untriggered"` または `"none"` を使います。

規模が大きく変更の少ないカタログでは、プライマリ環境のイメージにパッケージを組み込むか、準備済みのボリュームを共有スキルのルートディレクトリにマウントします。`skill_sync` に `{"mode": "shared", "overwrite": false, "cleanup": false}` を設定すると、Service はディレクトリをまとめて確認し、不足しているスキルのアーカイブだけを取得します。エージェントが同じスキルの異なるリビジョンを同時に使う場合は、永続ボリュームで `{"mode": "isolated"}` を指定します。キャッシュ済みのパッケージは再利用されます。パスとキャッシュの設定は、[スキルの公開](skill-publication.md)を参照してください。

Service は推論の前に、リビジョンのマニフェストからルート会話のカタログを作成します。`environment_preparation: "warmup"` を指定すると、環境インスタンスの起動をモデルの推論と並行して進められます。その環境を初めて使う操作で接続を開き、スキルの公開が完了するまで待ちます。パッケージを事前にイメージに組み込むか、キャッシュを事前に温めると、初回利用時の待ち時間を短縮できます。
