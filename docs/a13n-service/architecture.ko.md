---
title: '내부 아키텍처: 분산 실행, 리스 펜싱, 영구 기록'
sidebarTitle: 아키텍처 심층 분석
description: Service의 accept/claim/execute/seal 상태 머신, 리스 펜싱으로 보호하는 S3 체크포인트, 소유자 참조와 아웃박스를 이용한 객체 회수, Redis 기반 임시 SSE 스트림, 사용량 증분 집계 방식을 살펴봅니다.
---

`a13n-service`는 상태를 저장하지 않는 `control` 복제본과 리스를 받아 작업하는 `worker` 복제본을 늘려 여러 테넌트의 에이전트 실행을 수평 확장합니다. 이 과정에서 테넌트 간 격리를 엄격히 유지하고, 장애가 발생하면 실행을 복구하며, 데이터베이스 트랜잭션을 짧게 유지하는 방법을 살펴봅니다. 운영 명령과 API 사용법은 [Service 운영](operations.md)과 [에이전트, 대화, 실행](agents-and-runs.md)을 참고하세요.

## 실행(Run)의 4단계 상태 머신(`accept` → `claim` → `execute` → `seal`)

Service에서는 HTTP 요청 핸들러와 별개로 리스를 획득한 `worker` 복제본이 에이전트의 턴을 실행합니다. PostgreSQL 세션과 트랜잭션은 아래 네 단계에서 데이터베이스 상태를 원자적으로 변경할 때만 짧게 사용합니다. LLM 추론, 도구 응답 대기, 객체 업로드, SSE 스트리밍은 모두 트랜잭션 밖에서 처리합니다.

```mermaid
sequenceDiagram
    participant Client as 클라이언트
    participant Control as control 복제본
    participant PG as PostgreSQL (기준 데이터)
    participant Redis as Redis (작업 알림 및 SSE)
    participant Worker as worker 복제본
    participant S3 as 객체 스토리지 (zstd)

    Client->>Control: POST /api/v1/threads/{id}/inbox (Idempotency-Key)
    Control->>PG: 1. ACCEPT: inbox_entry 삽입 및 실행 설정 고정(리비전, 마운트, 정책)
    Control->>Redis: 워커에 새 작업 알림 발행
    Control-->>Client: 201 {thread, entry, run}
    Worker->>PG: 2. CLAIM: Attempt 리스 획득(하트비트로 갱신 + 토큰)
    loop 3. EXECUTE (DB 트랜잭션 외부)
        Worker->>Redis: 임시 AG-UI 스트림 프레임 발행
        Worker->>S3: 상태, 마지막 구간, 표시 페이지를 zstd로 압축해 불변 객체로 저장
        Worker->>PG: 짧은 트랜잭션에서 리스 검증, 실행 체크포인트 포인터 교체 및 정리 작업을 아웃박스에 등록
    end
    Worker->>PG: 4. SEAL: 실행 종료 상태, 출력, usage_at_seal 확정 및 웹훅을 아웃박스에 등록
```

1. **접수(Accept):** 호출자의 RBAC 권한(`run` 작업)을 확인하고 `(workspace_id, principal_id, request_key)` 조합으로 요청의 멱등성을 검증합니다. 이어서 `inbox_entries`에 행을 삽입합니다. 항목 유형은 `message`, `child_result`, `child_message`, `tool_result`, `browser_handback`, `desktop_handback` 중 하나입니다. 스레드에서 실행을 시작할 수 있으면 `agent_revision_id`, `app_activation`, `execution` 정책, `RunConfiguration`, `RequestContext`를 새 `runs` 행에 고정합니다.
2. **작업 확보(Claim):** `worker` 복제본은 처리할 수 있는 실행을 선택하고 시도 번호와 갱신 가능한 리스의 만료 시각을 담은 `Attempt` 행을 생성해 작업을 맡습니다. 워커는 즉시 DB 연결을 반환한 다음 `ExecutableAgent`를 생성합니다.
3. **실행(Execute):** 워커는 메모리에서 Harness를 구동하고 임시 이벤트를 Redis로 스트리밍합니다. 체크포인트 객체는 zstd로 압축해 시도마다 고유한 무작위 키로 S3에 업로드합니다. 이후 수 밀리초 단위의 짧은 PostgreSQL 트랜잭션에서 워커가 여전히 현재 시도의 리스를 보유하고 있는지 확인하고 포인터 교체를 커밋합니다.
4. **결과 확정(Seal):** 종료 상태(`completed`, `waiting`, `failed`, `cancelled` 중 하나)를 변경할 수 없도록 기록합니다. 체크포인트에 반영한 수신함 항목은 `consumed`로 표시하고 체크포인트 순번(`incorporated_checkpoint_seq`)을 기록합니다. `usage_at_seal`에 사용량 스냅샷을 저장하고 트랜잭션 아웃박스에 수명 주기 웹훅을 등록합니다.

## `Run`과 `Attempt`의 차이 및 좀비 워커의 쓰기 차단

논리적 실행인 **Run**과 워커가 실제로 작업을 수행하는 개별 시도인 **Attempt**를 구분합니다. 덕분에 워커가 중단되면 다른 워커가 실행을 이어받을 수 있고, 두 워커가 동시에 실행 상태를 갱신해 데이터가 손상되는 일도 방지합니다.

- **워커 장애 또는 선점:** 워커가 중단되고 해당 시도의 리스가 만료되면 정리 작업이 시도 횟수를 확인합니다. 한도에 도달하지 않았다면(`attempts < max_attempts`) 다른 워커가 실행을 맡을 수 있게 합니다. 새 워커는 `Attempt N+1`을 맡아 S3에서 마지막으로 커밋한 `runs.checkpoint`를 내려받습니다. 할당된 수신함 항목이나 `resume` 결정 중 `incorporated_checkpoint_seq`에 아직 반영되지 않은 항목을 다시 전달한 뒤, 처음에 고정한 에이전트 리비전과 **동일한** `run_id`로 실행을 이어갑니다.
- **업로드 전 리스 확인 및 포인터 보호:** 워커가 로컬에서 계산한 리스 잔여 시간이 `objects.timeout`초보다 짧으면 해당 시도에서는 S3 체크포인트 업로드를 시작하지 않습니다. S3 키(`orgs/{org}/runs/{run}/state/{attempt}/{128-bit-random}`)는 한 번만 사용하므로 네트워크 지연으로 이전 워커와 새 워커의 업로드가 겹쳐도 서로 다른 키에 기록합니다. 이후 이전 워커가 PostgreSQL에서 포인터를 교체하려 해도 `runs.current_attempt_id`가 이미 다음 시도를 가리키므로 트랜잭션이 거부됩니다.

## 소유자의 참조에 따른 객체 관리와 정리 전용 연결 풀

Service는 별도의 객체 카탈로그 테이블을 갱신하는 대신 조건 없이 S3 `PUT`을 수행합니다. 실행에서 커밋한 `checkpoint`나 `tail`, 화면 표시용 `pages` 카탈로그 또는 `compactions` 행에서 참조하는 객체만 유효한 것으로 간주합니다.

| 객체 키 접두사                                              | 내용                                                                                 | 회수 시점 및 조건                                                                                                  |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------ |
| `orgs/{org}/runs/{run}/state/{attempt}/{random}`            | `HarnessState`를 압축한 데이터(`a13n.usage` 제외)                                    | 포인터를 교체할 때 이전 상태와 마지막 구간의 키를 `checkpoint_cleanup` 아웃박스에 등록합니다.                      |
| `orgs/{org}/runs/{run}/tail/{attempt}/{random}` 및 `pages/` | 화면에 실시간으로 표시하는 대화의 마지막 구간과 페이지 단위로 확정한 AG-UI 대화 기록 | 새 시도가 실행을 인계받거나 실행 결과가 최종 확정되면 이전 시도에서 교체되었거나 참조가 끊긴 키를 찾아 정리합니다. |
| `orgs/{org}/runs/{run}/contents/` 및 `subagents/`           | 별도로 저장한 대용량 바이너리 데이터와 실행을 마친 인라인 서브에이전트의 체크포인트  | 나중에 실행을 분기하거나 이어갈 수 있도록 실행 결과를 확정할 때 보존 목록에 포함하고 목록을 고정합니다.            |
| `compactions/{workspace}/{hash}/{kind}.json`                | 백그라운드 컨텍스트 압축에 필요한 데이터를 모두 담은 입력과 요약 결과                | `checkpoint_cleanup`은 `disposition`이 확정되고 리스가 만료된 뒤 객체를 정리합니다.                                |

S3를 사용하는 배포 환경에서 `control` 또는 `all` 복제본은 정리 전용 연결 풀(`objects.cleanup_max_pool_connections`, 기본값 `4`)과 사용자 요청을 처리하는 읽기 연결 풀(`objects.max_pool_connections`, 기본값 `32`)을 분리합니다. 이렇게 하면 가비지 컬렉션이 키 접두사를 기준으로 객체를 스캔하는 동안에도 사용자 API의 읽기용 연결을 확보할 수 있습니다.

## 실시간 데이터와 확정 기록의 분리, 순번에 따른 사용량 증분 집계, 전문 검색

Service는 **변경할 수 없는 데이터베이스 기록**과 **기록에서 파생한 실시간 뷰**를 분리합니다. PostgreSQL의 `BEFORE UPDATE/DELETE` 트리거는 `audit_events`, `agent_revisions`, `skill_revisions`, `uploads`, `usage_records` 및 결과가 확정된 `runs` 행의 변경과 삭제를 차단합니다.

- **Redis의 임시 세션 스트림과 확정된 표시 페이지:** `GET /api/v1/sessions/{id}/stream`은 Redis Streams에 새로 추가되는 이벤트를 읽어 어느 `control` 복제본에서든 토큰을 즉시 스트리밍합니다. 재접속한 클라이언트와 Console 디버그 화면은 PostgreSQL과 S3에서 커밋된 표시 페이지와 마지막 구간을 가리키는 포인터를 읽습니다. 따라서 Redis가 재시작되어도 두 화면에 같은 기록이 표시됩니다.
- **`model_dispatches`를 통한 요청량 예약과 `usage_records`의 증분 집계:** 워커는 LLM을 호출하기 전에 매번 짧은 트랜잭션에서 `model_dispatches(call_id, ...)`에 예약을 기록해 `max_usage.requests` 한도에서 요청 한 건을 미리 확보합니다. 사용량은 기록 주체가 하나인 범위별로 순번이 뒤로 가지 않도록(`after_sequence <= stored_sequence`) 증분을 누적하며, 호출 시점의 `price_snapshot`을 고정해 적용합니다. 리스가 만료된 시도에서 뒤늦게 보고한 사용량도 기록하지만, 해당 시도가 체크포인트를 변경할 수는 없습니다.
- **PostgreSQL 확장 없이 Jieba와 `tsvector`로 실행 검색:** `text_query`로 `/sessions`, `/threads`, `/runs`의 결과를 필터링할 때는 GIN 인덱스를 적용한 PostgreSQL 내부 `tsvector` 열(`runs.search_vector`)을 사용합니다. DB 세션 밖에서 Python이 버전을 고정한 `jieba` 토크나이저로 텍스트를 항상 같은 방식으로 분할해 검색 벡터를 구성합니다. camelCase와 snake_case 식별자를 단어 단위로 나누고, 메시지의 앞뒤 부분을 합쳐 사용자 메시지는 최대 8 KiB, 어시스턴트 메시지는 최대 16 KiB까지 추출합니다. 벡터 크기를 512 KiB 이내로 유지하기 위해 중간 턴 중 오래된 것부터 순서대로 제외합니다(FIFO). 별도의 PostgreSQL C 확장은 필요하지 않습니다.
