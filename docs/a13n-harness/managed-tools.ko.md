---
title: 관리형 도구
description: Harness에서 Pydantic AI 도구에 고정 ID와 출력 한도를 부여하고 권한을 설정합니다.
---

도구에 고정된 권한 선택자와 자체 출력 예산이 필요하면 `HarnessTool`을 사용하세요. `ToolPermissionsCapability`로 도구 접근을 설정할 수 있으며, 일반 네이티브 도구와 로컬 MCP 도구에도 적용됩니다.

## `HarnessTool` 작성 및 권한 부여

도구마다 변경되지 않는 `tool_id`를 지정합니다. 권한 규칙이 이 ID를 사용하면 그룹화로 도구의 표시 이름이 바뀌어도 정책이 계속 적용됩니다.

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

`HarnessBuilder.build()`에 `capabilities`를 전달하세요. 도구 자체의 매개변수 스키마가 유효성 검증을 담당합니다. Harness는 관리형 도구의 인수가 유한한 JSON이며 64 KiB 이내인지 확인한 뒤, 타입을 갖춘 값으로 호출을 발송합니다. 관리형 타임아웃이 나면 작업 결과가 불확실하므로 다시 호출하기 전에 대상 상태나 제공자 접수 내역을 확인하세요.

## 도구 권한 선택

빌더에 `ToolPermissionsCapability`를 연결해 변경되지 않는 도구 ID(`HarnessToolMetadata.tool_id`, `tool/<toolset-id>/<name>`, `mcp/<source-id>/<name>`)와 규칙을 매칭합니다.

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

| 모드      | 결과                                                                             |
| --------- | -------------------------------------------------------------------------------- |
| `inherit` | 도구 선언의 기본값과 네이티브 `requires_approval` 설정을 따릅니다.               |
| `allow`   | 권한 확인 질문이나 위험 검토 없이 실행합니다.                                    |
| `deny`    | 발송하기 전에 거부합니다(JSON `error.code`를 포함한 `ToolFailed`).               |
| `ask`     | 보류 승인 요청(`deferred.approvals`)을 남기고 실행을 일시 정지합니다.            |
| `review`  | 검토 모델 또는 사용자 정의 `review()`로 위험도(`low`~`extra_high`)를 평가합니다. |

## 승인 처리와 출력 제한

- **승인:** 도구에서 `ctx.deps.tool_approval`을 확인하거나 `ApprovalRequired`를 발생시킬 수도 있습니다. 데이터 쓰기, 부수 효과가 있는 요청 발송, 유료 작업 시작 전에 승인받으세요. 승인으로 함수가 다시 실행될 수 있습니다. `DeferredToolResume(first.deferred, first.deferred.build_results(approvals={call_id: True}))`로 승인 대기 중인 묶음을 재개합니다([사람의 개입](human-in-the-loop.md) 참고).
- **출력 한도(`ToolOutputPolicy`):** `overflow="spill"`(기본값), `"truncate"`, `"fail"` 중 하나를 선택하세요. 기본값에서는 쓰기 가능한 실행 환경 마운트가 있으면 민감 정보를 가린 전체 출력을 `.a13n/tmp/tool-results/`에 기록합니다.

### 무인 실행

사용자 입력 없이 실행하려면 `RunBindings(unattended=True)` 또는 `RunBindings.embedded(unattended=True)`를 전달하세요. 외부 입력이 필요한 도구나 최종 권한이 `ask`, `deny`인 도구는 모델, Tool Search, CodeAct에 노출하기 전에 숨깁니다. 인라인 하위 실행은 이 모드를 상속합니다. 설정한 MCP 도구와 제공자 네이티브 도구 등 나머지 도구는 일반 정책에 따라 사용할 수 있습니다. 도구 메타데이터에 별도로 표시할 필요는 없습니다.

인수에 따라 달라지는 검사는 계속 수행합니다. 셸 검토나 다른 검사에서 승인이 필요하면 호출이 실패합니다. 예기치 않은 외부 입력 요청도 실패합니다. 무인 실행은 승인을 대신 부여하거나 응답을 기다리며 멈추지 않습니다.
