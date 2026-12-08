---
title: Managed tools
description: Give Pydantic AI tools stable IDs, bounded output, and configurable permissions in Harness.
---

Use `HarnessTool` when a tool needs a stable permission selector and its own output budget. Configure tool access with `ToolPermissionsCapability`; it also applies to ordinary native tools and local MCP tools.

## Author and authorize a `HarnessTool`

Give each tool a stable `tool_id`. Use that ID in permission rules so the policy still applies if the tool's visible name changes through grouping.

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

Pass `capabilities` to `HarnessBuilder.build()`. The tool's native parameter schema still controls validation. Harness checks that managed arguments fit in 64 KiB of finite JSON, then dispatches the typed values. A managed timeout leaves the outcome unknown; check the target or provider receipt before calling again.

## Select tool permissions

Attach `ToolPermissionsCapability` on the builder to match stable tool IDs (`HarnessToolMetadata.tool_id`, `tool/<toolset-id>/<name>`, or `mcp/<source-id>/<name>`):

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

| Mode      | Outcome                                                                  |
| --------- | ------------------------------------------------------------------------ |
| `inherit` | Keep the tool's declared default and native `requires_approval` setting  |
| `allow`   | Run without permission prompt or risk review                             |
| `deny`    | Reject before dispatch (`ToolFailed` with JSON `error.code`)             |
| `ask`     | Suspend the Run with a deferred approval request (`deferred.approvals`)  |
| `review`  | Score risk (`low`..`extra_high`) via reviewer Model or custom `review()` |

## Handle approvals and bound output

- **Approvals:** Tools can also inspect `ctx.deps.tool_approval` or raise `ApprovalRequired`. Request approval before writing data, sending a request with side effects, or starting paid work. Approval can run the function again. Resume a suspended approval batch with `DeferredToolResume(first.deferred, first.deferred.build_results(approvals={call_id: True}))` (see [Human-in-the-loop](human-in-the-loop.md)).
- **Output bounds (`ToolOutputPolicy`):** Choose `overflow="spill"` (default—writes full redacted output to `.a13n/tmp/tool-results/` when an Environment mount is writable), `"truncate"`, or `"fail"`.

### Unattended Runs

Pass `RunBindings(unattended=True)` or `RunBindings.embedded(unattended=True)` to run without human input. The Run hides external-input tools and tools with an effective `ask` or `deny` permission before exposing them to the model, Tool Search, or CodeAct. Inline children inherit this mode. Other tools, including configured MCP and provider-native tools, remain available under the usual policies. No tool metadata opt-in is needed.

Argument-dependent checks still run. If a Shell review or another check needs approval, the call fails. Unexpected requests for external input also fail. The Run neither grants approval nor suspends for a response.
