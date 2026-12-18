---
title: 수명 주기 웹훅 수신하기
description: Service에서 워크스페이스의 웹훅 엔드포인트를 설정하고 HMAC-SHA256 페이로드 서명을 검증한 뒤 실행과 일정의 수명 주기 이벤트를 멱등하게 처리합니다.
---

서버에서 스트림 연결을 유지하지 않고도 수명 주기 알림을 받으려면 웹훅을 사용합니다. 먼저 Service에서 접근할 수 있는 수신 서버를 준비합니다. 수신 서버는 서명을 검증하고 재시작 후에도 중복 이벤트를 식별할 수 있도록 처리 기록을 저장해야 합니다. 그다음 워크스페이스 관리자가 구독을 만들고 알림 한 건이 정상적으로 전달되는지 확인합니다.

## 웹훅

구독은 워크스페이스에서 선택한 수명 주기 이벤트를 수신 애플리케이션의 HTTPS 엔드포인트로 보냅니다. 구독을 관리하고 전송 기록을 확인하려면 워크스페이스 `admin` 권한이 필요합니다. 엔드포인트는 저장할 때와 알림을 전송할 때마다 배포 환경의 [아웃바운드 정책](configuration.md#outbound-requests)을 충족해야 합니다.

첫 테스트는 세 단계로 진행합니다. 구독을 만들고, 수신 서버에서 알림을 검증한 뒤, Console에서 해당 알림의 전송 완료 기록을 찾습니다. 이벤트를 발생시키기 전에 아래 설명에 따라 수신 서버에서 요청 본문의 원본 바이트를 검증할 수 있도록 준비합니다.

### Console에서 관리하기

1. 워크스페이스의 **Settings → Webhooks**를 열고 **Add Webhook**을 선택합니다.
2. 이름과 수신 서버의 엔드포인트 URL을 입력합니다. `run.waiting`, `run.completed`, `run.failed`, `run.cancelled`를 구독하려면 **Common outcomes**를 선택합니다.
3. 필요하면 특정 에이전트, 세션, 스레드의 이벤트로 범위를 제한합니다. 지정한 조건이 모두 일치해야 합니다.
4. **Create Webhook**을 선택합니다. 서명용 시크릿은 한 번만 표시되므로 대화 상자를 닫기 전에 수신 서버에 저장합니다.
5. 조건에 맞는 에이전트에 메시지를 제출하고 실행이 선택한 상태 중 하나에 도달할 때까지 기다립니다.
6. 웹훅의 **Deliveries**를 열고 목록을 새로 고친 뒤 상태와 페이로드를 확인합니다. 수신 서버에서 같은 `webhook-id`의 알림을 검증하고 수락했는지 확인합니다.

엔드포인트, 이벤트, 조건, 서명용 시크릿을 변경하려면 **Configuration → Edit**를 사용합니다. 현재 시크릿을 유지하려면 해당 필드를 비워 둡니다. 구독을 활성화하거나 비활성화하거나 삭제할 수도 있습니다. 변경 사항은 이후 알림부터 적용됩니다. 이미 대기열에 들어간 전송 건은 저장된 URL, 페이로드, 시크릿을 그대로 사용합니다. 구독을 삭제하면 전송 대기 중인 알림은 폐기되지만 이미 보낸 요청은 수신 서버에 도착할 수 있습니다. 다른 관리자가 먼저 구독을 편집했다면 현재 버전을 불러오고 보존된 편집 내용을 검토한 뒤 저장합니다.

### API로 생성하기

`AGENT`에는 기존 에이전트 ID를, `WEBHOOK_URL`에는 수신 서버의 HTTPS URL을 지정합니다. 이 요청에는 관리자 키를 사용합니다.

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/subscriptions" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"name\": \"Run outcomes\", \"url\": \"$WEBHOOK_URL\", \
       \"kinds\": [\"run.completed\", \"run.failed\", \"run.waiting\"], \
       \"filter\": {\"agent_id\": \"$AGENT\"}}"
```

응답으로 받은 구독 ID와 서명용 시크릿을 저장합니다. `signing_secret`을 생략하면 Service가 무작위로 생성한 32바이트로 시크릿을 만듭니다. 직접 지정할 때는 `whsec_` 뒤에 24~64바이트를 표준 Base64로 인코딩한 문자열을 붙입니다. 다른 형식을 사용하면 `invalid_argument`가 반환됩니다. 시크릿은 생성 시에만 반환됩니다.

애플리케이션에 필요한 이벤트를 `kinds`에 지정합니다.

| 이벤트 분류 | 유형                                                                                                                                                           |
| ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 실행        | `run.accepted`, `run.running`, `run.waiting`, `run.completed`, `run.failed`, `run.cancelled`                                                                   |
| 실행 시도   | `run_attempt.leased`, `run_attempt.running`, `run_attempt.succeeded`, `run_attempt.yielded`, `run_attempt.failed`, `run_attempt.cancelled`                     |
| 일정        | `schedule.enabled`, `schedule.paused`, `schedule.completed`, `schedule.archived`                                                                               |
| 일정 회차   | `schedule_occurrence.submitted`, `schedule_occurrence.skipped`, `schedule_occurrence.failed`, `schedule_occurrence.cancelled`, `schedule_occurrence.completed` |

`filter`는 `agent_id`, `session_id`, `thread_id`, `schedule_id`를 지원합니다. 지정한 식별자가 이벤트에 모두 존재하고 값이 일치해야 합니다. 일정 필터는 해당 일정에서 시작된 실행과 실행 시도에도 적용됩니다. 일정 정보만 있는 이벤트는 스레드 필터와 일치할 수 없습니다.

일정에서는 [작업 예약과 실행 완료](schedules.md#read-the-result)를 구분합니다. 일시 중지 상태로 일정을 만들면 이벤트가 발생하지 않고 활성 상태로 만들면 `schedule.enabled`가 발생합니다. 같은 일정 명령을 변경 없이 재시도해도 상태 변경 알림이 중복 생성되지 않습니다. 과거 이벤트는 다시 전송하거나 소급해서 채우지 않습니다.

`PATCH /api/v1/subscriptions/{id}`로 이름, URL, 이벤트 유형, 필터, `enabled`, `signing_secret`을 변경합니다. `DELETE`로 구독을 삭제합니다. 두 요청 모두 현재 버전의 `If-Match`가 필요합니다. 워크스페이스당 최대 구독 수는 `control.subscriptions`로 설정하며 기본값은 32개입니다.

### 예산 알림

**Settings → Webhooks**에서 구독할 이벤트에 **Budget warning**(`budget.warning`)과 **Budget exceeded**(`budget.exceeded`) 중 하나 또는 둘 다 추가합니다. 사용량을 한 번 집계하는 사이에 두 임계값을 모두 넘으면 Service는 초과 이벤트만 보냅니다. 페이로드에는 예산과 초기화 주기를 식별하는 정보, 관측된 금액, 가격이 책정되지 않은 요청 수가 포함됩니다. 워크스페이스와 서비스 계정의 알림까지 포함하려면 에이전트 필터를 비워 둡니다. 설정 방법은 [반복 예산](monitoring.md#set-a-recurring-budget)을 참고합니다.

### 페이로드와 서명

모든 알림은 JSON 형식의 `POST` 요청으로 전송됩니다. 실행 이벤트의 구조는 다음과 같습니다. 예시의 ID는 실제 값이 아닙니다.

```json
{
  "id": "obx_...",
  "type": "run.completed",
  "occurred_at": "2026-09-24T08:00:00+00:00",
  "workspace_id": "ws_...",
  "run": {"id": "run_...", "session_id": "sess_...", "thread_id": "thread_...", "agent_id": "ap_...",
          "agent_revision_id": "apr_...", "status": "completed", "trigger": "input", "wait_reason": null,
          "failure": null, "schedule_origin": null},
  "attempt": null
}
```

이벤트로 상태 변화를 파악합니다. 실행 상태, 요청 수락 시 확정된 옵션, 실행 결과가 필요하면 워크스페이스 읽기 권한으로 API에서 실행을 조회합니다. 실행 시도 이벤트의 `attempt`에는 `id`, `number`, `status`, `start_reason`, `yield_reason`, `failure`가 포함됩니다. 실패한 시도를 재시도할 때는 같은 실행이 다시 `accepted` 상태로 돌아갑니다. 이때 별도의 ID와 실패한 시도 정보가 포함된 새 `run.accepted` 알림이 생성됩니다. 이처럼 서로 다른 상태 변화를 실행 ID와 이벤트 유형만으로 중복 처리하지 않도록 주의합니다.

대기 상태에 들어간 실행의 기록은 확정되며 이력에는 대기 상태로 남습니다. 재개하면 새 ID로 후속 실행이 생성됩니다. 대기 알림을 받고 작업을 수행하기 전에 현재 스레드와 해당 스레드의 최신 실행을 조회합니다.

일정 이벤트는 `run`과 `attempt` 대신 `schedule`을 사용하며 여기에는 `id`, `session_id`, `agent_id`, `name`, `state`, `pause_reason`, `version`이 포함됩니다. 회차 이벤트는 `occurrence`를 사용합니다. 여기에는 입력 스냅샷을 제외한 식별자, 상태와 사유, 완료 정보가 간략한 이력으로 기록됩니다. 완료 정보에는 `execution_outcome`, `completion_run_id`, `completed_at`이 포함됩니다. 모든 유형의 이벤트에는 `id`, `type`, `occurred_at`, `workspace_id`가 공통으로 포함됩니다. 일정에 따라 시작된 실행에는 `run.schedule_origin: {schedule_id, occurrence_id}`도 포함됩니다.

[Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks) 라이브러리로 알림을 검증합니다. 원본 요청 본문을 변경하지 않고 다음 요청 헤더와 함께 검증기에 전달합니다.

| 헤더                | 의미                                                                                                                                                                        |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `webhook-id`        | 전송 ID입니다. 페이로드의 `id`와 같으며 중복 처리를 방지하는 키로 사용합니다.                                                                                               |
| `webhook-timestamp` | 서명 시각을 초 단위 Unix 타임스탬프로 나타냅니다.                                                                                                                           |
| `webhook-signature` | 시크릿을 Base64로 디코딩한 값을 키로 사용해 `{webhook-id}.{webhook-timestamp}.{body}`의 HMAC-SHA256을 계산합니다. 그 결과를 Base64로 인코딩하고 앞에 `v1,`을 붙인 값입니다. |

`standardwebhooks` 패키지를 설치한 Python 수신 서버에서는 다음과 같이 간단한 함수로 서명을 검증할 수 있습니다.

```python
from standardwebhooks import Webhook


def verify_event(secret: str, headers: dict[str, str], body: bytes) -> dict:
    return Webhook(secret).verify(body, headers)
```

이벤트를 처리하기 전에 이 함수를 호출합니다. HTTP 프레임워크에서 `WebhookVerificationError`가 발생하면 `4xx` 응답을 반환하도록 설정합니다. 검증에 성공하면 `webhook-id`로 중복 여부를 확인하고 처리할 이벤트를 영구 저장소에 기록한 뒤 `2xx`를 반환합니다. 검증하기 전에 본문을 다시 직렬화하지 않습니다. 검증기는 현재 시각과 5분 넘게 차이 나는 타임스탬프를 거부하므로 수신 서버의 시계를 동기화해 둡니다.

### 전송 및 재시도

Service는 상태가 변경될 때 조건에 맞는 전송 건도 함께 영구 저장하고 실패하면 정해진 횟수 안에서 재시도합니다. 전송 순서는 보장되지 않으며 같은 알림이 여러 번 도착할 수 있습니다. 수신 서버에 도달하지 못한 채 전송 상태가 `dead`로 바뀔 수도 있습니다. `control.webhook_timeout`(기본값 10초) 안에 `2xx` 응답을 받으면 전송 성공으로 처리합니다. 리디렉션은 따라가지 않습니다. 수신 서버가 이벤트를 수락한 뒤에도 시간 초과가 발생할 수 있으므로 재시도 요청에도 같은 중복 방지 절차를 적용합니다.

실패한 요청은 최대 대기 시간이 2초, 4초, 8초, … 순으로 늘어나는 지수 백오프 방식으로 재시도합니다. 대기 시간에는 20%의 무작위 변동을 적용하며 상한은 1시간입니다. 최대 시도 횟수는 `outbox.by_kind.webhook.max_attempts`로 정합니다. 설정하지 않으면 `outbox.defaults.max_attempts`(기본값 12회)를 사용합니다. 시도 횟수를 모두 소진하면 전송 상태가 `dead`로 바뀝니다.

`GET /api/v1/subscriptions/{subscription_id}/deliveries` 또는 Console의 **Deliveries**에서 전송 기록을 확인합니다. 기록은 최신순으로 표시되며 상태(`pending`, `delivered`, `dead`), 시도 횟수, 마지막 오류, 페이로드가 포함됩니다. 개별 전송 건을 조회하려면 목록 경로 뒤에 `/{delivery_id}`를 붙입니다.

수신 서버의 문제를 해결한 뒤 재전송할 수 있는 `dead` 상태의 전송 건에서 **Retry delivery**를 선택하거나 `POST /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}/redeliver`를 호출합니다. `202` 응답은 원래 ID, URL, 페이로드, 시크릿을 유지한 채 시도 횟수 한도를 초기화해 재전송 요청을 대기열에 넣었다는 뜻입니다. 전송 건을 다시 조회해 결과를 확인합니다.

기본적으로 전송 성공 기록은 성공 후 1일 동안, `dead` 상태의 기록은 해당 상태로 전환된 후 14일 동안 보관합니다. 보관 기간은 웹훅 아웃박스 정책에서 설정합니다.

기존 배포 환경을 업그레이드한다면 [웹훅 서명](upgrade-notes.md#webhook-signatures)을 확인합니다.
