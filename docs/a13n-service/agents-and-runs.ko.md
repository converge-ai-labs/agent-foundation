---
title: 에이전트, 스레드, 실행
description: Service 실행 API에서 에이전트 리비전을 고정하고, 메시지를 멱등하게 제출하고, 대기 중인 실행의 사용자 승인을 일괄 처리하고, 진행 중인 실행의 방향을 조정합니다.
---

모든 실행 엔드포인트는 `/api/v1` 아래에 있으며 [워크스페이스 API 키](http.md#authentication)를 사용합니다. 조회에는 `read`, 실행·방향 조정·중지에는 `run`, 에이전트 편집에는 `write` 권한이 필요합니다. 바로 실행할 수 있는 셸 스크립트는 [애플리케이션 연결하기](connect-application.md#direct-http-integration)를 참고합니다.

- **에이전트 리비전:** 버전이 지정되며 변경할 수 없는 설정입니다(`ap_...` + 리비전).
- **세션과 스레드:** 스레드는 대화 기록 하나를 담고, 세션은 분기하거나 비동기로 생성한 하위 스레드 등 관련 스레드를 묶습니다.
- **실행:** 스레드의 받은 편지함을 바탕으로 Service가 수락한 작업을 한 차례 진행하는 단위입니다.

## 에이전트

Console에서 **Agents → Create manually**를 선택하거나, `GET /api/v1/models`로 조회한 저장된 모델 키를 사용해 `POST /api/v1/agents`로 에이전트를 만듭니다.

```json
{
  "name": "Support",
  "config": {
    "model": "your-model-key",
    "instructions": "Answer product questions precisely."
  }
}
```

`POST /api/v1/agents/{agent_id}/revisions`에 `{config, note?, make_default?}`와 `If-Match`를 보내 설정을 편집하면 새 번호가 붙은 리비전이 게시됩니다. 리비전을 고정하지 않은 새 실행은 현재 기본 리비전을 사용하며, 진행 중인 실행은 이미 확정한 리비전을 유지합니다. 초안은 `POST /api/v1/agents/validate`로 검증합니다.

<span id="set-approvals-and-automatic-review"></span> <span id="configuration-fields"></span> <span id="context-compaction"></span> <span id="tool-permissions"></span> <span id="client-tools-and-questions"></span> <span id="subagents"></span>

- [에이전트 설정하기](agent-configuration.md)

## 대화 시작하기

고유한 `Idempotency-Key` 헤더와 함께 `POST /api/v1/threads`를 호출하면 스레드와 첫 받은 편지함 항목을 함께 생성합니다. `session_id`를 생략하면 세션도 만듭니다. 접수 응답에서 `{thread.id, thread.session_id, entry.id}`를 저장한 뒤 `entry.assigned_run_id`에 해당하는 [결과를 조회하거나 스트리밍](stream-and-read-results.md#results)합니다.

`/sessions`, `/threads`, `/runs`에 `?text_query=...`를 지정하면 이전 대화를 검색할 수 있습니다.

## 앱에서 실시간 대화 시작하기

`control` 또는 `all` 복제본에서 [Realtime API(알파)](realtime.md)를 사용합니다. 실시간 대화용 기본 모델을 선택하고, 앱 백엔드에서 일회용 티켓을 요청한 다음 클라이언트에 전달해 연결합니다. `ready` 이후 클라이언트는 선택한 모델이 지원하는 전송 방식과 입력 유형에 따라 텍스트, 오디오 또는 이미지를 보낼 수 있습니다. 같은 스레드에서 실행이 진행 중이지 않다면 새 호출에서 저장된 대화를 이어갈 수 있습니다.

## 메시지 제출하기

`POST /api/v1/threads/{thread_id}/inbox`에 `agent_id`, `input`, 선택 사항인 `delivery`, 새 `Idempotency-Key`를 보내 후속 메시지를 제출합니다.

- **`delivery: "steer"`(기본값):** 호환되는 진행 중 실행에 메시지를 전달해 방향을 조정합니다. 에이전트, 리비전 또는 옵션이 호환되지 않으면 `reason: "steer_incompatible"`과 함께 HTTP 409를 반환합니다. 별도 실행을 시작하려면 `next_run`을 사용합니다. 스레드가 유휴 상태라면 방향 조정 메시지로 실행을 시작할 수도 있습니다.
- **`delivery: "next_run"`:** 메시지가 받은 편지함에서 대기하다가 현재 실행이 끝나면 별도 실행을 시작합니다.

대기 중인 항목의 `blocked_by_run_id`는 응답을 기다리거나 스레드를 일시 중지시킨 실행을 가리킵니다. 스레드의 `If-Match`를 사용해 `PATCH` / `DELETE /api/v1/threads/{thread_id}/inbox/{entry_id}` 및 `PUT .../inbox/order`로 대기열의 `pending` 항목을 관리합니다. 실행 한 번에만 적용할 재정의나 요청 수 한도는 `options`로 전달합니다.

```json
{
  "options": {
    "max_usage": { "requests": 40 },
    "overrides": { "instructions": "Answer in German." }
  }
}
```

<span id="caller-headers"></span> <span id="command-environment-variables"></span> <span id="retained-tool-executions"></span>

대화 기록 가져오기, 호출자 헤더, 실행 정책은 [고급 실행 옵션](execution-options.md)을 참고합니다.

### 파일 첨부

`text`, 업로드한 [워크스페이스 `asset`](files-and-webhooks.md#assets), HTTP(S) URL, JSON을 조합해 1~32개의 콘텐츠 항목을 포함할 수 있습니다.

```json
{"content": [{"type": "text", "text": "Summarize this report."}, {"type": "asset", "asset_id": "ast_..."}]}
```

Service는 모델이 지원한다고 명시된 미디어를 해당 모델에 직접 보내거나, 최대 64 KiB의 텍스트를 인라인으로 전달하거나, `workspace` 환경이 마운트된 경우 파일을 `/workspace/.a13n/attachments/`에 씁니다.

## 대기, 승인, 질문

실행에 사용자 승인(`pending.approvals`)이나 클라이언트 도구 또는 `ask_user_question`의 응답(`pending.calls`)이 필요하면 실행 상태를 `waiting`으로 확정합니다.

```mermaid
sequenceDiagram
    participant App as 애플리케이션
    participant Service
    App->>Service: POST /threads 또는 /inbox
    Service-->>App: 실행 1 상태 = waiting (pending.approvals 및 pending.calls)
    App->>Service: POST /runs/{run_1}/resume (모든 응답 일괄 제출)
    Service-->>App: 후속 실행 2의 출력
```

### 대기 중인 실행 재개하기

대기 중인 ID 전체에 대해 `approvals`와 `calls`를 **모두** 작성해 새 `Idempotency-Key`와 함께 `POST /api/v1/runs/{run_id}/resume`에 제출합니다. 필요하면 보충 `input`도 보냅니다. Service는 기존 실행을 `waiting` 상태로 확정한 채 새 후속 실행을 생성합니다.

```json
{
  "approvals": {"call_delete": {"action": "deny", "reason": "Keep the file"}},
  "calls": {
    "call_question": {
      "status": "returned",
      "value": {"answers": {"Which color?": "blue"}}
    }
  }
}
```

승인 작업은 `{"action": "approve"}` 또는 `{"action": "deny", "reason": "..."}`이고, 호출 결과는 `{"status": "returned", "value": ...}` 또는 `{"status": "failed", "message": "..."}`입니다.

<span id="interrupt-fork-and-archive"></span>

## 취소, 분기, 보관

| 작업                                  | 엔드포인트                                                           |
| ------------------------------------- | -------------------------------------------------------------------- |
| 진행 중이거나 대기열에 있는 실행 중지 | `POST /api/v1/runs/{run_id}/cancel`                                  |
| 종료된 실행에서 새 스레드로 분기      | `POST /api/v1/runs/{run_id}/fork` (`fresh_environments`는 선택 사항) |
| 스레드 영구 종료                      | `POST /api/v1/threads/{thread_id}/archive` (`If-Match` 필요)         |

<span id="follow-a-session-stream"></span> <span id="traces"></span> <span id="find-and-improve-execution-issues"></span> <span id="configure-plugins-in-console"></span>

- [결과 스트리밍 및 조회](stream-and-read-results.md)
- [실행 점검 및 에이전트 개선](inspect-runs.md)
