---
title: 플랫폼 아키텍처와 권한 경계
sidebarTitle: 아키텍처 심층 분석
description: Harness, Stream Protocol, Environments, Envd, Harness UI, Service가 어떻게 계층을 이루고, 영속 상태의 결정 권한을 분리하며, 여러 계층에서 장애를 복구하는지 설명합니다.
---

일반 가이드에서는 에이전트를 구성하고 실행하는 방법을 안내합니다. 이 페이지에서는 **내부 동작**을 살펴봅니다. Agent Foundation의 구성 요소가 어떻게 단방향으로 결합되는지, 영속적으로 기록되는 사실마다 어떻게 하나의 저장소가 결정 권한을 갖는지, 그리고 일곱 복구 계층이 상태 일관성과 부수 효과의 안전성을 유지하면서 일시적 오류, 컨텍스트 초과, 워커 충돌을 어떻게 처리하는지 설명합니다.

## 단방향 구성 요소 계층

Agent Foundation의 모든 대화형 작업 환경과 분산 런타임은 같은 핵심 실행 엔진(`a13n-harness`)을 내장합니다. 의존성은 하위 계층으로만 향합니다. `a13n-harness`는 `a13n-harness-ui`와 `a13n-service`에 의존하지 않고, 데이터베이스 연결을 유지하지 않으며, 특정 배포 구조를 전제하지 않습니다.

```mermaid
flowchart TB
    subgraph Hosts["호스팅 및 제품 계층"]
        Service["Service (control + worker)<br/>멀티테넌트 RBAC, 인박스, 리스, S3/PG"]
        HUI["Harness UI (HarnessUiApp)<br/>로컬 YAML, SQLite WAL, TUI 및 WebUI"]
        CustomHost["사용자 정의 Python 애플리케이션"]
    end

    subgraph Core["프로세스 내부 에이전트 엔진"]
        Harness["Harness (ExecutableAgent)<br/>AgentDefinition, RunBindings, AgentContext, HarnessState"]
        Protocol["Stream Protocol<br/>HarnessEvent를 AG-UI로 변환 및 재생"]
        EnvExec["실행 환경에서의 실행<br/>EnvironmentConnector 및 EnvironmentExecution"]
    end

    subgraph Sandbox["실행 백엔드 및 전송 프로토콜"]
        Native["네이티브 어댑터<br/>직접 로컬 실행, Docker exec, 클라우드 SDK"]
        EIP["a13n-envd-client (EIP 0.5)<br/>ControlFrame JSON-RPC + 바이너리 DataFrame"]
        Envd["a13n-envd (Rust 데몬)<br/>OS 네임스페이스, Seatbelt, MXC, MicroVM, 이그레스 브로커"]
    end

    Service & HUI & CustomHost --> Harness
    Service & HUI --> Protocol
    Harness --> EnvExec
    EnvExec --> Native & EIP
    EIP --> Envd

    class Service,HUI,Harness,Protocol,EnvExec,EIP,Envd a13n
    class CustomHost app
    class Native ext
```

| 계층                | 구성 요소                                                                        | 핵심 불변 조건                                                                                                                                                           |
| ------------------- | -------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **실행 루프**       | [Harness](../a13n-harness/architecture.md)                                       | 메모리에서만 실행합니다. 불변 `AgentDefinition`, 새 `RunBindings`, 선택적 `HarnessState`를 받아 최종 결과 하나를 반환합니다.                                             |
| **이벤트 프레이밍** | [Stream Protocol](../a13n-stream-protocol/index.md)                              | 상태를 유지하지 않고 `HarnessEvent` 항목을 표준 AG-UI 프레임(`TEXT_MESSAGE_*`, `TOOL_CALL_*`, `STATE_SNAPSHOT`)으로 변환합니다.                                          |
| **샌드박스 런타임** | [Environments](../environments/index.md) 및 [Envd](../a13n-envd/architecture.md) | **대상 수명 주기**(VM 또는 컨테이너 생성과 중지)를 **Run별 실행**(Native 또는 EIP를 통한 `connector.open()`)과 분리합니다.                                               |
| **로컬 호스트**     | [Harness UI](../a13n-harness-ui/architecture.md)                                 | 한 명의 소유자가 사용하는 로컬 작업 환경입니다. 사람이 직접 편집할 수 있는 YAML/Markdown, SQLite WAL의 최신 메타데이터 포인터, 콘텐츠 주소 기반 체크포인트를 결합합니다. |
| **매니지드 플랫폼** | [Service](../a13n-service/architecture.md)                                       | 상태를 유지하지 않는 `control` API와 리스가 부여된 `worker` 실행 시도를 분리하는 멀티테넌트 분산 런타임입니다. PostgreSQL, S3, Redis를 사용합니다.                       |

## 사실마다 하나의 결정 권한

분산 에이전트 시스템에서 캐시, 이벤트 스트림, 텔레메트리 파이프라인이 트랜잭션 저장소와 각각 턴 완료 여부를 판단하면 결과가 어긋날 수 있습니다. Agent Foundation은 **각 사실의 최종 결정 권한을 한 곳에만** 부여합니다.

```mermaid
flowchart LR
    Accept["1. 호스트가 입력을 접수<br/>(인박스 / 접수증)"] --> Attempt["2. Harness Run 실행<br/>(프로세스 내부 실행 시도)"]
    Attempt --> Candidate["3. 후보 HarnessState<br/>(메모리 내 출력 및 상태)"]
    Candidate --> Commit["4. 호스트가 체크포인트 커밋<br/>(PG 포인터 / SQLite 헤드)"]
    Commit --> Deliver["5. 외부 전달<br/>(아웃박스 / 웹훅 / 클라이언트)"]
    Attempt -. "잠정 프레임" .-> Stream["실시간 스트림 (Redis / WS)"]
    Attempt -. "스팬 및 메트릭" .-> OTel["OpenTelemetry"]

    class Accept,Commit store
    class Attempt,Candidate a13n
    class Deliver,Stream,OTel ext
```

1. **입력 접수와 반영을 별도로 기록합니다.** Service의 `inbox_entries`에 메시지를 저장하거나 Harness UI에서 `RootRunReceipt`를 발행하면 호스트가 입력을 접수했다는 기록이 남습니다. 모델이 그 입력을 대화 기록에 반영한 시점은 커밋된 Run 체크포인트에 기록합니다.
2. **펜싱을 적용한 체크포인트 커밋으로 대화 기록을 갱신합니다.** `ExecutableAgent.run()`은 메모리에 후보 `HarnessRunResult`와 `HarnessState`를 생성합니다. 호스트가 펜싱이 적용된 쓰기로 체크포인트 포인터를 커밋하면 대화 기록이 갱신됩니다.
3. **실시간 스트림은 지연이 짧은 미리보기를 제공합니다.** 브라우저 WebSocket과 Service의 Redis SSE 스트림(`GET /api/v1/sessions/{id}/stream`)은 화면에 결과를 빠르게 표시합니다. 클라이언트는 재연결하거나 워커가 비정상 종료된 경우 PostgreSQL/SQLite에 커밋된 상태를 직접 기준으로 삼아 동기화합니다.
4. **사용량은 전용 원장에 기록합니다.** OpenTelemetry 스팬은 샘플링되거나 수집기 백프레셔로 누락될 수 있으므로 사용량 원장(Service의 `usage_records`, Harness의 `UsageSnapshot`)은 토큰 소비량과 요청 전송 시점의 가격 스냅샷을 별도의 저장 경로에 기록합니다.

## 세 가지 수명 주기의 분리와 불변 스냅샷 고정

모든 호스트는 상태를 세 가지 수명 주기로 나눕니다. 자격 증명과 연결 중인 소켓은 Run별 메모리에 두고, 진행 중인 Run에는 실행 중에 편집된 설정이 영향을 주지 않도록 합니다.

| 수명 주기                    | Harness 기본 구성 요소          | Harness UI 구현                                    | Service 구현                                                      |
| ---------------------------- | ------------------------------- | -------------------------------------------------- | ----------------------------------------------------------------- |
| **1. 빌드 시점 정의**        | `AgentDefinition` / `AgentSpec` | 승인된 YAML 세대와 적용할 설정이 확정된 Run 스냅샷 | 번호가 부여된 불변 `agent_revisions` 및 `skill_revisions`         |
| **2. Run별 실행 권한**       | `RunBindings` (`AgentContext`)  | 실행 시점에 확인한 자격 증명, MCP 연결 및 마운트   | 리스가 부여된 워커 `Attempt`와 복호화된 공급자 및 이그레스 시크릿 |
| **3. 이전 가능한 재개 상태** | `HarnessState` (JSON 바이트)    | SQLite가 참조하는 불변 체크포인트 파일             | `runs.checkpoint`가 참조하는 zstd 압축 S3 객체                    |

Service가 Run을 접수하거나 Harness UI가 작업을 시작하면 확정된 리비전 ID, 실행 정책, `RunConfiguration`(`allowed_hosts`, 확장 항목)을 **고정합니다**. 에이전트 프롬프트를 수정하거나 기본 모델을 교체하면 이후 Run에 즉시 반영됩니다. 이미 진행 중인 Run은 고정된 스냅샷을 기준으로 일관되게 완료됩니다.

## 일곱 계층의 장애 처리와 복구

각 오류는 해당 경계를 담당하는 가장 안쪽 계층에서 복구합니다. 외부 상태를 확정할 수 없으면 그대로 두고, 부수 효과를 일으키는 도구를 다시 실행하기 전에 상태를 명시적으로 확인합니다.

| 계층 (안쪽부터 바깥쪽 순서)            | 담당 구성 요소               | 처리하는 오류                                                              | 동작 방식과 안전 조건                                                                                                                                           |
| -------------------------------------- | ---------------------------- | -------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. HTTP 전송 재시도**                | 공급자 SDK / `RetryConfig`   | 스트림 커밋 전 TCP 연결 재설정 또는 HTTP `429` / `502` / `503`             | 도구가 실행되기 전에 HTTP 요청 경계에서 지수 백오프로 재시도합니다.                                                                                             |
| **2. 공급자 메시지 기록 복구**         | Harness `SelfHealingModel`   | 형식이 잘못되었거나 짝이 없는 도구 호출 메시지 순서를 공급자가 거부한 경우 | 요청당 한 번 정해진 규칙으로 기록을 정규화하여 공급자의 엄격한 검증을 통과하고 실행을 이어갑니다.                                                               |
| **3. 의미 단위 `ModelAttempt` 재시도** | Harness Run 코디네이터       | 모델이 응답을 생성하는 도중 공급자 스트림이 끊긴 경우                      | *같은* Harness Run 안에서 `ModelRecoveryPolicy`의 한도까지 재시도하며, 완료된 도구는 다시 실행하지 않습니다.                                                    |
| **4. 컨텍스트 초과 복구**              | Harness `ContextRecovery`    | 공급자가 `context_length_exceeded`로 요청을 거부한 경우                    | 기록을 압축한 뒤 다시 시도합니다. `context_recovery_pending`이 설정되어 있으면 호스트가 체크포인트를 커밋해야 합니다.                                           |
| **5. 결과가 없는 도구 호출 정리**      | Harness `tool_recovery`      | 도구 호출이 진행 중일 때 비정상 종료된 경우                                | 새로 확인한 권한으로 `idempotency="read_only"` 도구만 다시 실행합니다. 부수 효과가 있는 호출은 중단으로 표시해 모델이 먼저 상태를 확인하도록 합니다.            |
| **6. EIP 작업 및 Session 복구**        | `a13n-envd` 및 클라이언트    | 호스트와 샌드박스 데몬 사이에서 일시적으로 네트워크가 끊긴 경우            | `terminal_evidence` 영수증을 사용해 `operation_id`로 완료된 결과를 재생합니다. `session.attach`는 `owner_epoch`를 증가시켜 이전 클라이언트의 접근을 차단합니다. |
| **7. 분산 워커 인계**                  | Service `control` + `worker` | 워커 파드의 메모리 부족(OOM), 노드 선점 또는 리스 만료                     | 마지막으로 커밋된 `runs.checkpoint`와 아직 대화에 반영되지 않은 인박스 항목을 바탕으로 다른 워커에 리스가 부여된 새 `Attempt`를 할당합니다.                     |

## 심층 문서 목록

각 하위 시스템의 내부 동작을 더 자세히 살펴봅니다.

- **[Harness 실행 엔진](../a13n-harness/architecture.md):** 지연 스트림 준비, `ModelAttempt` 조율, 즉시 실행 방향 조정과 호스트가 보유한 도구 실행의 차이, 프롬프트 캐시 접두사 안정성, 재디코딩 없는 `HarnessState` 직렬화입니다.
- **[Harness UI 앱 및 저장소](../a13n-harness-ui/architecture.md):** 다섯 계층의 로컬 영속화, SQLite WAL을 보호하는 POSIX 권고 잠금, 유지되는 스레드 헤드와 불변 Run 구성의 차이, CRDT 기반 공동 초안입니다.
- **[Service 분산 런타임](../a13n-service/architecture.md):** `accept` → `claim` → `execute` → `seal` 상태 머신, 리스 펜싱이 적용된 S3 체크포인트 게시, 소유자 주도의 아웃박스 가비지 컬렉션, 단조 증가분을 이용한 사용량 집계입니다.
- **[Envd 및 EIP 전송 프로토콜](../a13n-envd/architecture.md):** JSON-RPC와 바이너리 데이터 프레이밍의 이중 평면, 작업 재생 분류, OS 샌드박스 백엔드(`bubblewrap`, `Seatbelt`, `MXC`, microVM), 커널을 경유하는 HTTPS 시크릿 주입입니다.
