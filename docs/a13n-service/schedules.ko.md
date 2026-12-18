---
title: 스케줄
description: cron 스케줄, 일회성 트리거, 중복 실행 방지, 개별 트리거 기록 감사를 통해 백그라운드 에이전트 실행을 자동화합니다.
---

**스케줄**을 사용하면 Service가 미래의 특정 시각이나 정해진 주기에 맞춰 프롬프트 또는 구조화된 페이로드를 에이전트에 자동으로 전달합니다. 매일 엔지니어링 요약 작성, 야간 시스템 로그 감사, 고객 보고서 발송 같은 작업은 분산 워커에서 독립적으로 백그라운드 실행됩니다.

## 스케줄 만들고 관리하기

Console에서 반복 스케줄을 직접 생성하고 테스트할 수 있습니다.

1. **Schedules → Create schedule**로 이동합니다.
2. 스케줄 이름을 지정합니다. 예: `Daily Morning Standup Report`.
3. **Recurring**을 선택한 다음 5개 필드로 구성된 cron 표현식(예: 월요일부터 금요일까지 오전 9시는 `0 9 * * 1-5`)과 사용할 IANA 시간대(예: `America/New_York`, `Asia/Shanghai`)를 입력합니다.
4. **Preview next times**를 눌러 예정 시각 5개를 현지 시간과 UTC로 확인합니다.
5. 대상 에이전트를 선택하고, 특정 리비전으로 고정할지 최신 기본 리비전을 따를지 정합니다. 프롬프트에 지시를 입력합니다. 예: *"전날의 git 커밋과 열린 PR을 바탕으로 팀의 주요 작업을 정리합니다."*
6. **Delivery target**에서 매번 새 스레드를 만드는 **New thread each time**(독립 보고서에 권장) 또는 하나의 스레드를 계속 사용하는 **Reuses one thread**(장기 로그에 적합)를 선택합니다.
7. 스케줄을 저장합니다. 새 스케줄의 초기 상태는 `paused`입니다.
8. **Run once**를 눌러 즉시 수동으로 테스트 실행합니다. 출력을 열어 도구 호출과 응답을 확인합니다.
9. **Enable**을 눌러 cron에 따른 자동 실행을 활성화합니다.

Service 스케줄은 **중복 실행을 방지**합니다. 다음 cron 시각이 되었을 때 이전 트리거의 작업이 아직 대기 중이거나 끝나지 않았다면, Service는 `overlap` 사유로 새 트리거를 건너뜁니다.

## 일회성 스케줄

미래의 지정된 시각에 한 번만 실행해야 하는 작업(예: 예정된 유지보수 시간에 승인된 스키마 변경 사항 배포)은 다음과 같이 설정합니다.

1. 스케줄 생성 창에서 **One time**을 선택합니다.
2. 실행할 날짜와 시각을 선택합니다.
3. 스케줄을 저장하고 활성화합니다.
4. 지정한 시각이 되면 Service가 작업을 전달하고 스케줄 상태를 `completed`로 표시하며 실행 결과를 기록합니다.

일시적으로 제출에 실패하면 최대 지연 허용 시간(기본값 300초) 안에 재시도할 수 있습니다. 재시도는 마감 시각과 시도 횟수 한도를 따르므로 실행이 보장되지는 않습니다.

## 결과 확인하기

스케줄이 발동할 때마다 Service는 해당 트리거의 처리 과정을 추적하는 \*\*트리거 기록(Occurrence)\*\*을 생성합니다.

| 트리거 기록 상태 | 의미                                                                        |
| :--------------- | :-------------------------------------------------------------------------- |
| `pending`        | 트리거를 처리할 계획이 저장되었으며 제출은 아직 완료되지 않았습니다.        |
| `submitted`      | 받은 편지함에 메시지가 저장되었습니다. 대기 중이거나 실행 중일 수 있습니다. |
| `completed`      | 트리거에 따른 실행이 끝났습니다. 실행 결과를 확인합니다.                    |
| `failed`         | 제출이 거부되었거나 시도 횟수 한도에 도달했습니다.                          |
| `skipped`        | 이전 작업과 겹치거나 지연 허용 시간이 지나 제출하지 않았습니다.             |
| `cancelled`      | 스케줄 변경으로 제출 대기 중인 트리거가 취소되었습니다.                     |

스케줄 기록 표에서 트리거 행을 클릭하면 생성된 출력과 정확한 도구 인수를 확인하거나 **Debug** 화면에서 전체 실행 트레이스를 살펴볼 수 있습니다.

## 제출 실패

일시적인 제출 실패에는 상한이 있는 지수 백오프를 적용해 재시도합니다. 재시도는 `Retry-After`를 따르며 트리거의 마감 시각과 시도 횟수 한도 내에서 진행합니다. 마감 시각이 지나면 `skipped`, 재시도 한도를 모두 소진하면 `failed`가 됩니다. 권한이나 대상 문제로 계속 실패하면 스케줄이 자동으로 일시 중지될 수 있습니다. 잘못된 입력이나 예기치 않은 내부 오류는 해당 트리거만 실패로 처리하며 이후 트리거는 계속 활성 상태로 유지합니다. 트리거 기록에서 `reason`과 `last_error`를 확인합니다.

트리거가 `submitted`이면 메시지가 받은 편지함에 전달된 상태입니다. 진행 중인 실행 뒤에 대기 중인 메시지도 포함합니다. 실행이 실패해도 메시지를 다시 제출하지 않습니다.

## HTTP API 사용하기

Service API로 스케줄을 생성하거나 업데이트하고, 스케줄에 따른 작업을 전달할 수 있습니다.

멱등성 키와 함께 `POST /api/v1/schedules`를 호출합니다.

```json title="create_schedule.json"
{
  "name": "Daily Morning Standup Report",
  "schedule": {
    "type": "cron",
    "expression": "0 9 * * 1-5",
    "timezone": "America/New_York"
  },
  "target": {
    "mode": "new_thread",
    "session_id": null
  },
  "invocation": {
    "agent_id": "agent_reporter_123",
    "agent_revision_id": null,
    "payload": {
      "content": [
        {
          "type": "text",
          "text": "Generate the morning engineering summary."
        }
      ]
    }
  }
}
```

응답은 스케줄 ID와 현재 ETag를 반환합니다.

```json
{
  "id": "sched_abc123",
  "name": "Daily Morning Standup Report",
  "state": "paused",
  "created_at": "2026-11-20T10:00:00Z"
}
```

API로 즉시 수동 테스트 실행을 요청하려면 다음 명령을 실행합니다.

```bash
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/schedules/sched_abc123/dispatch" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "If-Match: $SCHEDULE_ETAG" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{}'
```

자주 쓰는 스케줄 관리 엔드포인트는 다음과 같습니다.

| 작업                      | HTTP 요청                                               |
| :------------------------ | :------------------------------------------------------ |
| **스케줄 상세 조회**      | `GET /api/v1/schedules/{id}`                            |
| **설정 업데이트**         | `PATCH /api/v1/schedules/{id}` (`If-Match` 필요)        |
| **스케줄 활성화**         | `POST /api/v1/schedules/{id}/enable`                    |
| **스케줄 일시 중지**      | `POST /api/v1/schedules/{id}/pause`                     |
| **스케줄 보관**           | `POST /api/v1/schedules/{id}/archive` (`If-Match` 필요) |
| **트리거 기록 목록 조회** | `GET /api/v1/schedules/{id}/occurrences`                |

### 트리거 간에 환경과 브라우저 재사용하기

각 트리거의 대화 기록을 분리하면서 같은 워크스페이스 파일과 브라우저 로그인 상태를 재사용할 수 있습니다. `target.mode`를 `new_thread`로 지정한 다음 생성 요청의 `invocation`에 아래 필드를 추가합니다. 예시 ID를 같은 워크스페이스에 있는 리소스의 ID로 바꿉니다. 두 리소스 중 하나만 선택해도 됩니다.

```json
{
  "environments": [{"name": "workspace", "environment_id": "env_0123456789abcdef01234567"}],
  "browser_binding": {"browser_id": "browser_0123456789abcdef01234567"}
}
```

수동으로 한 번 실행을 요청한 다음 해당 트리거의 첫 실행을 엽니다. `environment_mounts`와 `browser_binding`에서 선택한 리소스 ID를 확인합니다. Service는 트리거를 전달할 때 리소스 ID, 상태, 접근 권한을 검사합니다. ID에 해당하는 리소스를 찾지 못했거나 리소스가 해제되었거나 접근 권한이 취소되었다면 트리거 기록에서 실패 사유를 확인합니다.

기본적으로 스레드는 브라우저 프로필과 로그인 상태를 공유하고 탭은 각자 관리합니다. `target.mode: "thread"`를 사용한다면 대상 스레드에 리소스를 바인딩하고 위의 초기 설정 필드 두 개를 생략합니다.

## 실시간 상태 확인 및 기록 조회하기

예약된 작업이 시작될 때 실행 진행 상황을 실시간으로 확인하려면 세션 스트림에 연결합니다.

```text
GET /api/v1/sessions/{session_id}/stream
```

SSE 스트림은 실시간 토큰 청크와 함께 `schedule` 및 `occurrence`의 상태 변화를 전송합니다. 자동 알림이 필요하면 `schedule_occurrence.completed` 이벤트를 구독하는 [웹훅](webhooks.md)을 설정해 Slack, 이메일 또는 내부 모니터링 시스템으로 보고서를 바로 보냅니다.
