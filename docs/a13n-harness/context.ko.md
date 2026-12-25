---
title: 컨텍스트와 작업 상태
description: 런타임과 워크스페이스 컨텍스트를 동적으로 입력하고, 작업 메모와 할 일 목록을 유지하며, 긴 대화 기록을 압축합니다.
---

컨텍스트 Capability는 모델 요청마다 필요한 정보를 보탭니다. 작업 상태는 구조화한 작업과 메모를 다음 턴으로 넘기고, 압축은 긴 대화도 모델의 컨텍스트 창에 담을 수 있게 합니다.

## 목적에 맞는 기능 선택

| 필요한 정보 또는 동작                       | 기능                                                                           |
| ------------------------------------------- | ------------------------------------------------------------------------------ |
| 현재 시간, 사용량, 실행 메타데이터          | `RuntimeContextCapability`                                                     |
| 워크스페이스 구조 또는 프로젝트 `AGENTS.md` | `WorkspaceOutlineCapability`와 `FileContextCapability`                         |
| 여러 턴에 걸친 작업과 메모                  | [작업 상태](#working-state)(`WorkingStateCapability`)                          |
| 장기간 유지하는 스레드의 기록 단축          | `CompactionCapability`, `HandoffCapability`, `executable.compact(...)` 중 하나 |
| 제공자의 컨텍스트 한도 초과 후 복구         | 컨텍스트 복구(기본 활성화)                                                     |
| 여러 스레드에 공유할 영속 지식              | [파일 또는 레코드 메모리](memory.md)                                           |

## 내장 및 사용자 정의 컨텍스트 추가

`HarnessBuilder`에 내장 워크스페이스 컨텍스트 Capability를 연결하거나 `AbstractModelContextCapability`를 구현하세요. 정적 블록이 바뀐 경우에만 추가하려면 `request.history.matches_latest(block)`을 사용합니다.

```python
from a13n_harness.capabilities import (
    FileContextCapability,
    RuntimeContextCapability,
    WorkspaceOutlineCapability,
)
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextPlacement,
    ModelContextProjection,
)


class WorkspaceGuide(AbstractModelContextCapability):
    async def wrap_model_context(self, ctx, request, handler):
        projection = await handler(request)
        block = ModelContextBlock(
            source_id="example.guide",
            key="workspace",
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content="Workspace guidance: run focused tests before committing.",
        )
        if request.history.matches_latest(block):
            return projection
        return ModelContextProjection(blocks=(*projection.blocks, block))
```

`FileContextCapability`는 논리적 실행당 한 번 워크스페이스 루트의 `AGENTS.md`를 읽습니다. 바로 아래 디렉터리의 `AGENTS.md`와 `.agents/skills` 진입점 정보도 찾습니다.

## 작업 상태

`WorkingStateCapability`는 구조화한 메모와 작업 체크리스트를 `HarnessState`에 저장합니다. 따라서 원본 메시지 기록의 크기는 그대로 유지하면서 여러 턴과 체크포인트, 기록 압축을 거쳐도 작업 상태는 남습니다. 독립 스레드 간에 공유할 정보는 [메모리](memory.md)에 담으세요.

## 실행 설정과 호스트 규칙

`RunBindings`에 `RunConfiguration`을 전달하면 도구와 플러그인이 확장 설정과 HTTP(S) 호스트 허용 목록을 공유합니다.

SDK Run은 기본적으로 `private_network_access="deny"`를 사용해 공개 주소에만 직접 연결합니다. 로컬 Ollama, 개발 서버 또는 MCP 엔드포인트를 사용하려면 `RunBindings(configuration=RunConfiguration(private_network_access="allow_local"))`를 전달하세요. `allowed_hosts`는 별도로 적용되며, 직접 연결에서 알려진 클라우드 메타데이터 주소는 계속 차단됩니다.

### 호스트 규칙과 정규 표현식

`allowed_hosts=None`은 모든 호스트를 허용하고 빈 집합은 전부 거부합니다. 항목마다 정규화한 전체 호스트 이름을 비교(`re.fullmatch`)합니다. 정확한 호스트 이름 또는 `regex:` 패턴을 쓸 수 있습니다.

```python
from a13n_harness import RunBindings, RunConfiguration

configuration = RunConfiguration(
    allowed_hosts={
        "api.vendor.example",
        r"regex:(api|docs)\.example\.com",
        r"regex:(?:[a-z0-9-]+\.)*assets\.example\.com",
    },
    extensions={"example.reader": {"images": True}},
)
bindings = RunBindings.embedded(configuration=configuration)
```

## 필터

요청 필터는 저장된 기록을 변경하지 않고 외부로 보내는 모델 요청을 변환합니다.

- **콜드 스타트 필터:** 일정 시간 동안 실행이 없으면 이미 소비한 오래된 도구 결과의 긴 문자열을 줄입니다. 읽어 온 `SKILL.md`는 예외입니다.
- **이미지 준비 필터:** `model_characteristics.image_input` 한도(개수, 보존 비율, 최대 base64 바이트 수, GIF 정책)를 적용합니다.

## 긴 스레드 압축

진행 중 자동 압축, 에이전트가 명시적으로 시작하는 인계, 호스트가 실행 사이에 시작하는 압축 중에서 선택하세요.

```python
from a13n_harness.capabilities import (
    CompactionCapability,
    CompactionPolicy,
    HandoffCapability,
)

# 1. Automatic compaction during a Run (defaults to 90% of context_window_tokens):
compaction = CompactionCapability(CompactionPolicy(trigger_tokens=100_000))

# 2. Agent-called summarize tool:
handoff = HandoffCapability()

# 3. Host-triggered out-of-band compaction on a settled checkpoint between Runs:
# compacted = await executable.compact(previous_state=saved_state)
```

새 작업 전에 요약을 제안하려면 `RunBindings.embedded(task_summary_reminder="initial_input")`을 전달합니다. `HandoffConfiguration.new_task_summary_reminder_threshold`의 기본값은 모델 컨텍스트 창의 `0.50`입니다. 해당 에이전트에서 최초 알림을 끄려면 `None`으로 설정하세요. 도구 결과 뒤에 보내는 알림은 `summary_reminder_tokens`로 별도 제어하며, `include_summary_reminder=False`는 두 알림을 모두 끕니다.

Harness는 기록을 요약한 뒤 압축한 `HarnessState`에 현재 작업 메모와 할 일을 보존하고 `CompactionSummaryEvent`를 내보냅니다. 별도 경로에서 백그라운드 압축을 실행한 호스트는 `run()` 또는 `stream()`에 `previous_state`와 함께 `compaction_result`를 전달할 수 있습니다.
