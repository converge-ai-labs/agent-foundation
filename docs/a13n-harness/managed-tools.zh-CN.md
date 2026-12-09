---
title: 受管工具
description: 为 Harness 中的 Pydantic AI 工具配置稳定标识、输出上限和调用权限。
---

需要为工具指定稳定的权限选择器和独立的输出上限时，可以使用 `HarnessTool`。通过 `ToolPermissionsCapability` 配置调用权限，普通原生工具和本地 MCP 工具也适用。

## 编写并授权 `HarnessTool`

为每个工具指定稳定的 `tool_id`，再用该 ID 编写权限规则。即使工具分组改变了模型看到的名称，规则仍然有效。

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

构建 Agent 时，把 `capabilities` 传给 `HarnessBuilder.build()`。工具原有的参数 Schema 仍负责校验。Harness 会确认受管参数能表示为不超过 64 KiB 的有限 JSON，再把类型转换后的值交给工具。超时表示执行结果未知；再次调用前，先检查目标状态或 Provider 的执行回执。

## 选择工具权限与自动风险审查

在构建器中挂载 `ToolPermissionsCapability`，按稳定工具 ID（`HarnessToolMetadata.tool_id`、`tool/<toolset-id>/<name>` 或 `mcp/<source-id>/<name>`）匹配规则：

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

| 模式      | 效果                                                                |
| --------- | ------------------------------------------------------------------- |
| `inherit` | 保留工具声明的默认行为与原生 `requires_approval` 设置               |
| `allow`   | 直接执行，不触发权限审批或风险审查                                  |
| `deny`    | 在工具执行前拒绝（抛出带 JSON `error.code` 的 `ToolFailed`）        |
| `ask`     | 挂起当前 Run 并生成延迟审批请求（`deferred.approvals`）             |
| `review`  | 由审查模型或自定义 `review()` 评估风险（`low`..`extra_high`）后决策 |

## 处理审批与输出上限

- **人工审批：** 工具内部也可读取 `ctx.deps.tool_approval` 或抛出 `ApprovalRequired`。写入数据、发送有副作用的请求或启动收费任务之前，应先申请审批。审批通过后，框架可能重新调用工具函数。挂起后使用 `DeferredToolResume(first.deferred, first.deferred.build_results(approvals={call_id: True}))` 恢复运行（见[人机协作](human-in-the-loop.md)）。
- **输出截断与落盘（`ToolOutputPolicy`）：** 支持 `overflow="spill"`（默认，在存在可写环境挂载时将脱敏后的完整输出写入 `.a13n/tmp/tool-results/`）、`"truncate"` 或 `"fail"`。

### 无人值守运行

在没有人工输入的情况下，使用 `RunBindings(unattended=True)` 或 `RunBindings.embedded(unattended=True)`。需要外部输入的工具，以及生效权限为 `ask` 或 `deny` 的工具，不会出现在模型、Tool Search 或 CodeAct 的工具列表中。内联子 Agent 继承此模式。已配置的 MCP 工具和模型提供方的原生工具等其他工具仍遵循常规策略，无需额外声明工具元数据。

运行仍会执行依赖调用参数的检查。如果 Shell 审查或其他检查要求人工批准，该次调用会失败。意外请求外部输入的调用也会失败。运行不会自动批准，也不会挂起等待答复。
