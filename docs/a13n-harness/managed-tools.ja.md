---
title: 管理対象ツール
description: Harness で Pydantic AI のツールに安定した ID、出力の上限、設定可能な権限を付与します。
---

権限ルールで変わらず参照できる識別子や、ツール独自の出力上限が必要な場合は `HarnessTool` を使います。ツールのアクセス権は `ToolPermissionsCapability` で設定します。この設定は通常のネイティブツールとローカルの MCP ツールにも適用されます。

## `HarnessTool` を作成して権限を設定する

ツールごとに安定した `tool_id` を指定します。権限ルールでこの ID を使えば、グループ化によって公開名が変わってもポリシーを適用できます。

```python
from a13n_harness.tools import (
    HarnessTool,
    HarnessToolMetadata,
    ToolOutputPolicy,
    ToolPermissions,
    ToolPermissionsCapability,
)
from pydantic_ai.capabilities import Capability


def read_record(record_id: int) -> dict[str, int]:
    return {"record_id": record_id}


tool = HarnessTool(
    read_record,
    harness_metadata=HarnessToolMetadata(
        tool_id="records.read",
        output_policy=ToolOutputPolicy(max_inline_bytes=4096, max_output_bytes=16384),
    ),
)
permissions = ToolPermissionsCapability(ToolPermissions(rules={"records.read": "allow"}))
capabilities = (Capability(tools=[tool], id="records"), permissions)
```

`HarnessBuilder.build()` に `capabilities` を渡します。検証には引き続きツール本来のパラメータースキーマを使います。Harness は管理対象の引数が有限の JSON 値だけで構成され、64 KiB に収まることを確認してから、型付きの値を渡して呼び出します。管理対象ツールがタイムアウトした場合、操作結果は不明です。再度呼び出す前に、ターゲットやプロバイダーの受領情報を確認してください。

## ツールの権限を選ぶ

ビルダーに `ToolPermissionsCapability` を追加し、安定したツール ID（`HarnessToolMetadata.tool_id`、`tool/<toolset-id>/<name>`、`mcp/<source-id>/<name>`）でマッチさせます。

```python
from a13n_harness.capabilities import ToolReviewConfig, ToolReviewRule, ToolRiskLevel
from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability

permissions = ToolPermissionsCapability(
    ToolPermissions(
        default="inherit",
        rules={
            "environment.shell_exec": "review",
            "filesystem.remove": "ask",
            "tool/reporting/*": "review",
            "mcp/untrusted-source/*": "deny",
        },
    ),
    review=ToolReviewConfig(
        model="review-model",
        instruction="Treat private customer data exports as high risk.",
        shell_instruction="Treat irreversible shell operations as extra-high risk.",
        risk_threshold=ToolRiskLevel.EXTRA_HIGH,
        on_flagged="deny",
        rules={
            "tool/reporting/*": ToolReviewRule(
                risk_threshold=ToolRiskLevel.HIGH, on_flagged="approval_required"
            ),
        },
    ),
)
```

| モード    | 結果                                                                      |
| --------- | ------------------------------------------------------------------------- |
| `inherit` | 宣言済みの既定値とネイティブの `requires_approval` 設定を引き継ぐ         |
| `allow`   | 許可の確認やリスク審査なしで実行する                                      |
| `deny`    | 送信前に拒否する（JSON の `error.code` を含む `ToolFailed`）              |
| `ask`     | 承認リクエスト（`deferred.approvals`）を返し、実行を一時停止する          |
| `review`  | 審査用モデルや独自の `review()` でリスク（`low`〜`extra_high`）を評価する |

## 承認を扱い、出力を制限する

- **承認:** ツール側で `ctx.deps.tool_approval` を確認するか、`ApprovalRequired` を送出することもできます。データの書き込み、副作用のあるリクエストの送信、課金対象の処理の開始前に承認を要求してください。承認後に関数が再度実行される場合があります。承認待ちで停止した一括処理は、`DeferredToolResume(first.deferred, first.deferred.build_results(approvals={call_id: True}))` で再開します。[人の判断を取り入れるツール](human-in-the-loop.md)も参照してください。
- **出力の上限（`ToolOutputPolicy`）:** `overflow="spill"`（既定値。書き込み可能な環境マウントがあれば、機密情報を除去した出力全体を `.a13n/tmp/tool-results/` に保存）、`"truncate"`、`"fail"` から選びます。

### 無人実行

人の入力なしで実行するには、`RunBindings(unattended=True)` または `RunBindings.embedded(unattended=True)` を渡します。実行時には、外部入力を求めるツールと、有効な権限が `ask` または `deny` のツールを、モデル、ツール検索、CodeAct に公開する前に除外します。インラインの子エージェントもこのモードを引き継ぎます。設定済みの MCP やプロバイダーのネイティブツールなど、ほかのツールには通常のポリシーが適用されます。このモード専用のツールメタデータは不要です。

引数によって変わるチェックは引き続き行います。シェルの審査などで承認が必要になった場合や、予期しない外部入力の要求があった場合、呼び出しは失敗します。無人実行は承認を与えたり、応答を待って一時停止したりしません。
