---
title: '내부 동작 원리: 실행 엔진, 상태, 복구'
sidebarTitle: 아키텍처 심층 분석
description: 스트림 실행 준비와 지연 실행, ModelAttempt 루프, 즉시 지시 반영 시 제어권 전환, 프롬프트 캐시 접두부 유지, HarnessState 직렬화 등 Harness의 내부 동작을 살펴봅니다.
---

이 문서에서는 `ExecutableAgent`를 빌드하고 `run()`, `stream()`, `live()`, `compact()`를 호출할 때 `a13n-harness` 내부에서 어떤 일이 일어나는지 설명합니다. API 사용법은 [에이전트와 실행](agents-and-runs.md), [상태 저장과 실행 재개](state-and-resume.md)부터 살펴보세요.

## 빌드 시 컴파일과 실행 준비 9단계

`HarnessBuilder.build()`는 불변 객체인 `AgentDefinition`을 한 번만 컴파일합니다. 이때 활성화된 플러그인의 팩터리를 결정하고 사용자가 선언한 커스텀 `Capability` 타입을 검증합니다. 별도로 정의한 비용 관련 Capability가 설정을 재정의하지 않는 한 `PricingCatalog`도 이때 고정합니다. Pydantic AI의 `Agent.from_spec()`은 한 번만 호출하므로 여러 실행(Run)이 동시에 진행되어도 정적 스키마를 다시 만들지 않고 공유합니다.

`executable.stream(...)` 또는 `run(...)`에 진입하면 모델이나 도구가 네트워크 I/O를 시작하기 **전에** 다음 9단계를 정해진 순서로 수행합니다.

1. **환경 입력 검증:** 연결을 열지 않고 `environment`, `environments`, `default_environment` 또는 `RunBindings.environment`를 정규화합니다.
2. **식별자 할당:** 외부에 공개할 Harness `run_id`를 생성합니다. `previous_state.thread_id`가 있으면 유지하고, 없으면 새 `thread-...` ID를 발급합니다.
3. **비활성 마운트 등록:** 실행과 스레드의 계보를 나타내는 메타데이터와 함께 `EnvironmentSource` 객체에 내부 정보가 드러나지 않는 마운트 ID를 할당합니다.
4. **초기 마운트 스냅샷 공개:** 마운트 경로를 한 번에 원자적으로 공개합니다. 실제 샌드박스는 도구나 `input_factory`가 처음 접근할 때 엽니다(**지연 활성화**).
5. **`input_factory` 실행:** 팩터리가 지정되어 있으면 `RunInputFactory(RunPreparationContext)`를 최대 한 번 실행합니다.
6. **입력 내용 정규화:** 텍스트와 미디어를 원래 순서대로 불러오고, 적용 대기 중인 `compaction_result`나 `DeferredToolResume`이 있으면 반영합니다.
7. **`AgentContext` 구성:** `thread_id`, `AgentContextState`, 바인딩된 `Environment` 파사드, `RunConfiguration`, `RequestContext`, 빌드한 `SubagentCollection`을 고정합니다.
8. **실행별 플러그인 바인딩:** `BoundPluginContext`를 고정하고 `ContextualMCP`를 대체할 인스턴스를 논리적 실행마다 한 번만 결정합니다. 내부 재시도에서도 같은 MCP 인스턴스를 사용합니다.
9. **미들웨어 체인 구성:** 바깥쪽 `AbstractHarnessPlugin.wrap_run()` 훅을 준비합니다. 실제 실행은 호출자가 스트림에서 첫 항목을 요청할 때 시작합니다.

## 논리적 실행과 내부 `ModelAttempt` 루프

Harness의 논리적 실행 하나에는 공개 `run_id`, `AgentContext`, 환경 범위, 플러그인 호출, `RunUsage` 사용량 기록이 각각 하나씩 대응합니다. 실행 도중 스트림이 일시적으로 끊기거나, 컨텍스트 한도를 초과해 압축이 필요하거나, 사용자 지시를 즉시 반영해야 할 때는 내부적으로 **여러 `ModelAttempt`를 순차적으로 실행**할 수 있습니다.

```mermaid
sequenceDiagram
    participant Caller as 호출자
    participant Harness as Harness 코디네이터
    participant Plugins as 플러그인 미들웨어
    participant PAI as Pydantic AI 실행 시도
    participant Model as LLM 제공업체

    Caller->>Harness: async with executable.stream(...)
    Harness->>Harness: 9단계 준비 (지연 실행: 모델 I/O 시작 전)
    Caller->>Harness: __anext__()
    Harness->>Plugins: wrap_run(exchange, call_next)
    loop 허용 횟수 내에서 ModelAttempt 순차 실행
        Harness->>PAI: run_stream_events(attempt_id, conversation_id=thread_id)
        PAI->>Model: 스트리밍 요청 및 도구 호출 루프
        alt 검증된 출력 또는 네이티브 지연 호출 배치
            PAI-->>Harness: 최종 상태 후보
        else 일시적인 스트림 중단 또는 즉시 지시 반영
            PAI-->>Harness: 일부 메시지와 완료된 도구 호출 결과
            Harness->>Harness: 기록 확정, 오류 시 백오프, AgentContext와 MCP 유지
        end
    end
    Harness->>Plugins: 미들웨어를 역순으로 거쳐 최종 상태 후보 처리
    Harness->>Harness: 최종 HarnessState 내보내기 및 열린 환경 마운트 닫기
    Harness-->>Caller: HarnessRunResultEvent (정리 완료 후에만 발행)
```

각 `ModelAttempt`는 Pydantic AI에 고유한 시도 ID를 전달합니다. 텔레메트리 데이터를 서로 연결하고 게이트웨이에서 같은 프롬프트 캐시를 계속 사용할 수 있도록 `conversation_id=thread_id`는 그대로 유지합니다. Service 같은 호스트는 Harness의 논리적 실행 하나를 영구 기록되는 워커 실행 시도 **한 번**에 대응시킵니다. 내부 `ModelAttempt` 재시도는 같은 워커 실행 시도 안에서 진행하며, 이미 완료된 도구 호출 결과를 재사용합니다.

## 즉시 지시 반영과 호스트가 관리하는 도구 실행

`steer(..., immediate=False)`는 다음 모델 턴으로 전환할 때 반영할 사용자 지시를 대기열에 넣습니다. 지시를 반드시 즉시 반영하려면(`immediate=True`) `RunBindings.tool_execution`(`ToolExecutionRuntime`)이 필요합니다. Harness는 준비 대기 시간인 5초 안에 현재 실행 단계를 확인하고 이에 따라 제어권을 넘기는 방식을 원자적으로 결정합니다.

| `steer(immediate=True)` 호출 시 실행 단계 | 내부 처리 방식                                                                                                                                                                                                                                             |
| ----------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **주 모델의 응답 생성**                   | 실행 중인 `ModelAttempt`를 취소하고 남은 이벤트를 모두 처리합니다. 이미 생성된 응답 중 사용할 수 있는 부분을 대화 기록에 반영한 뒤 새 지시와 함께 다음 `ModelAttempt`를 시작합니다.                                                                        |
| **도구 호출 검토, 검증 또는 실행**        | 기존 네이티브 실행 시도를 유지하면서 지원되는 호출(`exec-*` 셸 및 최상위 CodeAct)에 대한 포그라운드 대기를 해제하고, 호스트가 계속 관리하는 실행의 접수 정보를 기록합니다. 백그라운드 프로세스를 종료하지 않고도 모델에 새 지시를 즉시 전달할 수 있습니다. |

지시를 즉시 반영해도 `ModelRecoveryPolicy`의 실패 허용 횟수는 차감되지 않습니다. `export_state()`를 호출하면 아직 반영하지 않은 지시 메시지도 `steering` Capability 네임스페이스에 스냅샷으로 저장됩니다. 따라서 정상 종료 후 다시 시작해도 대기 중인 지시가 유지됩니다.

## 프롬프트 캐시 접두부 유지와 컨텍스트 구성

최신 LLM 제공업체는 같은 대화의 여러 턴에 걸쳐 공통 접두부의 키와 값(KV)을 캐시합니다. 이전 메시지를 수정하거나 시스템 프롬프트 맨 앞에 매번 달라지는 타임스탬프를 넣으면 캐시 적중률이 크게 떨어집니다. Harness는 다음 세 가지 방식으로 접두부를 일정하게 유지합니다.

1. **`ModelContextBlock`을 끝에만 추가:** `AbstractModelContextCapability`를 구현한 Capability는 `REQUEST_EPILOGUE`처럼 키가 있는 블록을 출력합니다. `request.history.matches_latest(block)`을 호출하면 워크스페이스 개요나 가이드가 이전과 같을 때 다시 추가하지 않습니다.
2. **원본을 변경하지 않는 요청 필터:** **콜드 스타트 필터**는 장시간 유휴 상태가 이어지면 이전의 대용량 도구 출력을 잘라냅니다. 이미 읽은 `SKILL.md` 파일은 그대로 둡니다. **이미지 준비 필터**는 `image_input`의 바이트 수와 이미지 개수 제한을 적용합니다. 두 필터 모두 모델에 보낼 요청만 가공하고 원본 `message_history`는 유지합니다.
3. **초과분 디스크 저장과 객체 참조 전송:** `ToolOutputPolicy(overflow="spill")`는 크기 제한을 초과한 출력을 쓰기 가능한 마운트의 `.a13n/tmp/tool-results/`에 저장하고 기록에는 정해진 크기만큼만 미리 보기를 남깁니다. 마찬가지로 `object_ref_tools`는 메시지 기록과 승인 카드에 간결한 `ObjectStore` 참조만 남깁니다. 권한 검사를 통과한 후 실제로 도구를 실행하는 단계에서만 base64 데이터를 바이트로 복원합니다.

## 재디코딩이 필요 없는 `HarnessState` 구조와 비정상 종료 후 복구

`HarnessState`(`schema_version="1"`)는 자격 증명을 포함하지 않는 불변 Pydantic 모델로, 다음 다섯 필드를 담습니다.

| 필드                  | 내용과 내부 최적화 방식                                                                                                                                                                                        |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread_id`           | 변경할 수 없는 대화 식별자(`thread-<32-hex>` 또는 호스트의 `<prefix>_<id>`)입니다. `state.fork()`를 호출할 때만 새 스레드 ID를 발급하고 `environment_states`를 비웁니다.                                       |
| `message_history`     | 원본과 분리된 `ModelMessage` 튜플입니다. `state.to_json_bytes()`는 검증을 마친 대화 기록의 UTF-8 원본 바이트를 다시 디코딩하거나 인코딩하지 않고 그대로 사용합니다.                                            |
| `agent_context_state` | `capability_id`를 키로 사용하는 버전 정보가 있는 JSON 맵입니다. `a13n.usage`, 작업 상태, CodeAct `store`, 인라인 서브에이전트 등을 담습니다. 업그레이드 후에도 인식할 수 없는 플러그인 키를 그대로 유지합니다. |
| `environment_states`  | 마운트 이름을 키로 사용하며 자격 증명이 없는 `EnvironmentState` 값을 담는 맵입니다. 마운트를 해제하기 전에 다른 마운트 작업이 끼어들지 못하도록 차단한 상태에서 값을 수집합니다.                               |
| `refs`                | 호스트가 선택적으로 제공하는 `StateStore`를 가리키는 `StoredRef` 튜플입니다. 크기가 큰 인라인 하위 체크포인트나 바이너리 데이터를 별도로 저장할 때 사용합니다.                                                 |

배치 처리 도중 중단된 체크포인트에서 실행을 재개할 때(`tool_recovery="declared"`) Harness는 `message_history`에서 응답이 없는 `ToolCallPart` 항목을 확인합니다.

- `recovery_retryable()`로 명시적으로 표시한 호출은 **새로 전달한** `RunBindings`의 권한과 승인 규칙에 따라 자동으로 다시 실행합니다. 단일 실행에 부여한 승인은 해당 실행에서만 유효합니다.
- 부수 효과가 있는 호출이나 알 수 없는 도구의 호출에는 중단 사실을 명시한 `ToolReturnPart` 레코드를 생성합니다. 이 레코드는 이전 프로세스가 호출 도중 종료되었음을 모델에 알리고, 다시 시도하기 전에 외부 상태를 확인하도록 안내합니다.
