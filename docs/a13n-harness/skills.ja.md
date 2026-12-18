---
title: スキルを見つけて使う
sidebarTitle: スキル
description: 再利用できる手順を SKILL.md にまとめ、ワークスペースや組織のスキルディレクトリをスキャンし、Harness の実行ごとに公開するスキルを制御します。
---

**スキル**は、再利用できる指示を `.agents/skills/<name>/SKILL.md` に記述し、手順に必要な補助ファイルと一緒にまとめたものです。`SkillsCapability()` は利用可能なスキルの名前と説明をカタログとしてモデルへの指示に追加します。モデルは `DynamicEnvironmentCapability` が提供する `view` で、必要になった時点で `SKILL.md` を読めます。

## スキルを追加して実行する

<span id="add-a-skill"></span>

`.agents/skills/<name>/SKILL.md` に手順を書き、その先頭に YAML フロントマター（`name`、`description`）を置きます。

```markdown title=".agents/skills/code-review/SKILL.md"
---
name: code-review
description: Review a code change for correctness and maintainability.
---

# Code review

Report findings with file paths.
```

エージェントの構築時に `SkillsCapability()` と `DynamicEnvironmentCapability(...)` を追加します。検出されたスキルのうち、特定の実行（Run）にバインドするものを絞り込むには、`RunBindings.skill_selection` を指定します。

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.capabilities import SkillsCapability
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

agent = HarnessBuilder().build(
    AgentSpec(model="openai-responses:gpt-5"),
    output_type=str,
    capabilities=(
        SkillsCapability(),
        DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
    ),
)

result = await agent.run(
    "Review the latest diff.",
    environment=workspace_source,  # see Environments: PreparedSource
    bindings=RunBindings.embedded(skill_selection=frozenset({"code-review"})),
)
```

| `RunBindings.skill_selection` | 実行にバインドされるカタログ                                             |
| ----------------------------- | ------------------------------------------------------------------------ |
| `None`（デフォルト）          | 重複を解消したあとの、検出された全スキル                                 |
| 空でない `frozenset`          | 指定した名前のスキルのみ（見つからない場合は `skill_selection_unknown`） |
| `frozenset()`                 | スキルをバインドしない                                                   |

## 組織のスキルソースとマテリアライザーを追加する

組織で共有するスキルのルートディレクトリ（`FileSkillSource`）や、検出前に実行する `SkillMaterializer` フックを `SkillManager` 経由で追加できます。

```python
from a13n_harness.capabilities import FileSkillSource, SkillManager, SkillsCapability

manager = SkillManager.default(
    additional_sources=(
        FileSkillSource("organization", ("/environment/shared/skills",), required=True),
    )
)
capability = SkillsCapability(manager)
```

同名のスキルが複数ある場合、デフォルトでは後から評価されるソースが優先されます。重複をエラーにするには `SkillsPolicy(conflict="error")` を指定します。

## ホストのコードからカタログをスキャンする

- **`FileOperator` を直接使う場合：** `await manager.scan(files=files)` が `tuple[SkillCatalogItem, ...]` を返します。
- **開いている `BoundEnvironment` を使う場合：** `catalog = await manager.scan_environment(environment=env)` が `BoundSkillCatalog` を返します。非同期処理を挟んで解決済みのパスを再利用する前に、`catalog.require_current(env)` を呼び出してください。

## 必要になったときだけスキルを公開する

エージェントが多数の専門スキルを持つ場合、ツールに紐づく手順を初期プロンプトから外しておき、該当するツールやコマンドを呼び出したときだけ事前確認を求められます。

`SKILL.md` のフロントマターに `expose-in-instructions: false` と1つ以上の `triggers` エントリを追加します。複数のエントリは **OR** 条件で評価されます。1つでも一致すると実行が一時停止し、モデルは `SKILL.md` を読んで呼び出しを見直してから先に進めます。

```markdown title=".agents/skills/site-release/SKILL.md"
---
name: site-release
description: Build and publish documentation releases safely with site-cli.
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
  - shell: [site-cli, build]
  - path: docs/**
  - tool: mcp/linear/*
  - tool_group: site-release
---

# Site release

Run preflight checks before publishing and link the release issue in Linear.
```

モデルが `SKILL.md` を全文読むと（`view` で1ページ以上をファイル末尾まで読む、`read_skill` を使う、またはインラインのレビュー結果で受け取る）、文書がモデルの有効なコンテキストにある間、そのスキルのすべてのトリガーで確認済みとして扱われます。非公開のスキルでも、通常どおりのパスで読み込めます。Markdown を `view` で読む際の拡張枠と、コールドスタート時に内容を保持する動作も変わりません。

### シェルコマンドのトリガー

`shell` トリガーは、`environment.shell_exec` の呼び出しを実行ファイルのベース名と、任意指定のサブコマンドのリテラルな先頭部分（最大4トークン）で照合します。リスト（`[site-cli, publish]`）またはスペース区切りの文字列（`site-cli publish`）で指定できます。複数のサブコマンドを対象にするには、`- shell:` エントリを複数並べます。

| `shell_exec` に渡すコマンド               | `shell: [site-cli, publish]` に一致 | 補足                                                                                    |
| ----------------------------------------- | ----------------------------------- | --------------------------------------------------------------------------------------- |
| `site-cli publish --prod`                 | はい                                | 実行ファイル名とサブコマンドの先頭部分が一致します。                                    |
| `TOKEN=1 /usr/local/bin/site-cli publish` | はい                                | 先頭の環境変数代入とディレクトリ部分は取り除きます。                                    |
| `cd web && env -- site-cli publish 2>&1`  | はい                                | クォートされていない `&&`、`\|`、`;`、改行で分割し、リダイレクトは無視します。          |
| `site-cli build`                          | いいえ                              | 別のサブコマンドです。対象にするには `- shell: [site-cli, build]` を追加します。        |
| `site-cli --verbose publish`              | いいえ                              | `publish` の前にグローバルフラグがあります。この場合は `- shell: site-cli` を使います。 |
| `echo "site-cli publish"`                 | いいえ                              | クォートされた文字列引数です。                                                          |
| `cat <<'EOF'\nsite-cli publish\nEOF`      | いいえ                              | ヒアドキュメントの本文は読み飛ばします。                                                |
| `sh -c "site-cli publish"`                | いいえ                              | ラッパーやサブシェルに渡す文字列の中身は展開しません。                                  |

サブコマンドの前にグローバルフラグを取ることが多い CLI や、CLI 全体を1つのスキルで扱う場合は、サブコマンドを省略します（`- shell: site-cli`）。非公開の CLI スキルは `<available-skills>` に出ないので、モデルが CLI の存在を把握できるよう、常時読み込まれる指示にインストール済みの CLI を列挙する、短い概要スキルを出しておくなどして、手がかりを添えてください。

### MCP ツール、プレフィックス、Tool Search プロキシ

`tool` トリガーは、ツールの権限判定で使う正規の ID（`tool_id`）で照合します。表示用のラッパーを使っても、この ID は変わりません。

- **組み込みツール：** `filesystem.edit`、`filesystem.*` など、ドット区切りの名前空間です。
- **MCP サーバー：** `mcp/<source_id>/<tool_name>` または `mcp/<source_id>/*` です。`<source_id>` は `MCPServer.id` に対応します。たとえば `MCPServer(id="linear")` のツール ID は `mcp/linear/create_issue` になります。
- **関数またはコネクターのツールセット：** `tool/<source_id>/<tool_name>` または `tool/<source_id>/*` です。

よくある次の2つの構成でも、トリガールールを変える必要はありません。

- **プレフィックスを付けた、または名前を変更した MCP ツール：** MCP ツールセットを `PrefixedToolset` や `RenamedToolset` でラップすると、モデルに見える名前（`lin_create_issue`）だけが変わります。Harness は `tool_id` を解決する際に標準ラッパーを取り除くため、`- tool: mcp/linear/*` は引き続き一致します。独自のラッパーでツール名を変更する場合は、先にソースを `ToolIdentityToolset` でラップしてください。上流の MCP サーバー自体が `tools/list` でプレフィックス付きの名前を返す場合は、その名前に合わせるか、`mcp/<source_id>/*` を使います。
- **Tool Search プロキシ（`ToolSearchCapability`）：** 外側のプロキシである `call_tool` を指定せず、実際に実行するツール（`mcp/linear/*`）を対象にします。読み取り専用の検出呼び出し（`discover_tools`、`describe_tool`）は中断せずに実行されます。モデルが一致するツールを `call_tool` で呼び出すと、Harness は対象ツールに対してレビューゲートを適用し、構造化されたレビューチェックポイントを `call_tool` 経由でそのまま返します。`CodeActCapability` の内部でも同じ境界で確認が行われます。

`- tool_group: site-release` を使うと、指定した [Tool Search](tool-search.md) のプロキシグループに属するツールすべてに一致します。グループ名は大文字・小文字を区別し、ASCII の英数字、アンダースコア、ハイフンを使って1〜32文字で指定します。先頭は英字にし、`__` は避けてください。関連する関数や MCP ツールは小さなグループにまとめ、同じワークフローで使う CLI コマンドには別途 `shell` ルールを設定します。1回の呼び出しで照合されるのは1〜2スキルを目安にしてください。短いスキル1つだけに一致する場合、`reject_and_inline` なら別の読み取りを省けます。数十のスキルに一致するような広いグループでは、レビューの往復が増え、チェックポイントで読める対象数の上限を超えることがあります。

### Python で公開範囲とレビュー時の渡し方を設定する

エージェント全体のカタログ公開範囲、レビュー時の渡し方、スキル単位の上書きは `SkillsCapability` で指定します。

```python
from a13n_harness.capabilities import (
    ShellCommandTrigger,
    SkillCatalogExposure,
    SkillGatePolicy,
    SkillOverride,
    SkillsCapability,
    SkillTriggerOverride,
    ToolGroupTrigger,
    ToolTrigger,
)

capability = SkillsCapability(
    exposure=SkillCatalogExposure(mode="untriggered"),
    gate=SkillGatePolicy(delivery="reject_and_inline", max_inline_bytes=12_000),
    overrides={
        "site-release": SkillOverride(
            trigger_override=SkillTriggerOverride.append(
                ShellCommandTrigger.command("site-cli preview"),
                ToolTrigger(tool_id="mcp/linear/*"),
                ToolGroupTrigger(group="site-release"),
            ),
        ),
    },
)
```

- **公開モード：** `mode` を省略すると（`None`）、各スキルの `expose-in-instructions` に従います。`untriggered` は有効なトリガーがないスキルだけを公開します。公開範囲を明示するには `all`、`none`、`selected`（`names=...`）を指定します。
- **配信モード：** `reject`（デフォルト）は実行を一時停止し、`view` や `read_skill` で読むための `SKILL.md` のパスを返します。`reject_and_inline` は、一致するスキルが1つだけで、`max_inline_bytes`（最大 `20,000` バイト）以内に収まるときに `SKILL.md` の全文をレビューチェックポイントに含めます。`off` はトリガーによる一時停止を無効にします。
- **上書きモード：** スキルごとの `trigger_override` には、`inherit`（デフォルト）、`none`（トリガーを消去）、`replace`、`append`（重複を除き、1スキルあたり最大128トリガー）を指定できます。`SkillGatePolicy` は、1回の実行で同じスキルが連続して呼び出しを止められる回数（`max_blocks_per_skill`、デフォルトは4）と、各チェックポイントに載せるレビュー対象の数（`max_skills_per_checkpoint`、デフォルトは8）を制御します。

トリガーに一致した呼び出しは、`code: "skill_review_required"` と `executed: false` を含む案内用チェックポイントを、正常な応答として返します。モデルはパスで示された、またはインラインで渡された `SKILL.md` を読み、補助ファイルが必要か確認したうえで、呼び出しをやり直すか調整します。実際に呼び出しを進める際も、ツール実行の権限は適用されます。Live のリアルタイムセッションでは、カタログと読み取りツールが公開され、トリガーによる一時停止は行いません。

CodeAct の内部で呼び出しが一致すると、`paused_for_skill_review` を返してそのフィードが停止します。先に実行した呼び出しや並行して実行した呼び出しは、すでに反映されている場合があります。`completed_calls` とスキルの指示を確認し、残りの作業を判断してください。`run_code` のインラインインタープリターはリセットされますが、明示的に保存した値は保持されます。

## 大規模なカタログを扱う

`SkillsPolicy.max_skills` はデフォルトで2,048、最大で10,000です。`SkillManager.default(policy=...)` はワークスペースルートにも同じ上限を使いますが、`README.md` などのファイルも入るように最低256エントリを確保します。プロンプトを小さく保つには `SkillCatalogExposure(mode="untriggered")` を使うか、公開するスキルを少数に絞って明示します。ホストがすでにパッケージのマニフェストを検証している場合は、`ManifestSkillSource` を渡すと、そのカタログエントリを再利用し、マウントを開くときにファイルを配置できます。

```python
from a13n_harness.capabilities import SkillCatalogExposure, SkillsCapability, SkillsPolicy
from a13n_harness.capabilities.skills import ManifestSkillSource, SkillCatalogItem, SkillManager

source = ManifestSkillSource(
    source_id="organization",
    roots=("/workspace/org-skills",),
    items=(
        SkillCatalogItem(
            name="site-release",
            description="Release the documentation site.",
            path="/workspace/org-skills/site-release",
        ),
    ),
)
capability = SkillsCapability(
    manager=SkillManager((source,), policy=SkillsPolicy(max_skills=5_000)),
    exposure=SkillCatalogExposure(mode="untriggered"),
)
```

実行環境を使うエージェントでカタログを完全に非公開にする場合は、`SkillsPolicy(max_skills=5_000, preparation="background")` と `SkillCatalogExposure(mode="none")` を設定します。スキルの公開範囲の上書きと MCP スキルサーバーは未設定のままにします。スキャンとトリガーの準備は最初のモデルリクエストと並行して行われます。最初のツール呼び出しでは準備の完了を待ち、準備に失敗していれば、ツールを実行する前にエラーを返します。テキストだけの応答なら、カタログの準備を待たずに完了できます。プロンプトにスキルを含める場合や、準備時のエラーを推論より前に検出したい場合は、デフォルトの `eager` モードを使ってください。
