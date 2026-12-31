---
title: HTTP API
description: Harness UI의 WebUI HTTP API 및 관리 MCP 엔드포인트로 스레드를 만들고 실행 방향을 조정하며, 수신함에 항목을 게시하고 업데이트를 스트리밍합니다.
---

WebUI 리스너는 자동화를 위한 JSON HTTP API, WebSocket 채널, 관리 MCP 엔드포인트를 제공합니다. 인스턴스 키(`Authorization: Bearer $HUI_API_KEY`)로 인증하며, 전체 스키마는 `/api/openapi.json` 또는 `/reference/harness-ui-openapi.json`에서 확인합니다.

## MCP로 프로젝트, 스레드, 수신함 관리

Streamable HTTP MCP 클라이언트를 `Authorization: Bearer <instance-key>`와 함께 `$HUI_URL/api/automation/mcp`에 연결합니다.

- **프로젝트와 스레드:** `list_projects`, `get_project`, `create_project`로 프로젝트를 관리하고 `list_threads`, `get_thread(thread_id)`로 대화를 확인합니다. `create_thread(prompt, project_id?)`로 대화를 시작합니다. `send_thread_message(thread_id, message)`는 스레드가 대기 중이면 실행을 시작하고 진행 중이면 실행 방향을 조정합니다. `list_threads`는 프로젝트(`project_id` 또는 `projectless`), 담당 코디네이터(`coordinator_thread_id`), 실행 여부(`active_only`: 실행 중은 `true`, 대기 중은 `false`)로 필터링할 수 있습니다. 코디네이터를 만들려면 프로젝트 ID와 `coordinator: true`를 전달합니다. 실행을 중지하려면 `get_thread`로 실행 중인 `receipt_id`를 읽고 `stop_thread(thread_id, expected_receipt_id)`를 호출한 다음 `get_thread`로 종료를 확인합니다.
- **수신함에 게시:** `post_to_inbox(thread_id, kind, title, message)`에 기존 일반 스레드, 코디네이터 스레드, Bot의 `thread_id`와 `kind`(`result`, `needs_human`, `milestone`), 독립적인 Markdown `message`를 전달합니다. 대화 턴을 추가하거나 실행을 시작하지 않고 [수신함](webui.md#read-your-inbox)의 `item_id`를 반환합니다. `inbox.enabled`가 필요합니다. [HTTP 수신함 라우트](#inbox)를 참고합니다.

## 스레드 생성 및 입력 제출

다음 예제를 `conversation.sh`에 저장합니다. `HUI_URL`과 `HUI_API_KEY`가 필요합니다.

```bash title="conversation.sh"
#!/usr/bin/env bash
set -euo pipefail
: "${HUI_URL:?Set the listener origin}"
: "${HUI_API_KEY:?Set the instance key}"

api() {
  local path=$1
  shift
  curl --silent --show-error --fail-with-body \
    -H "Authorization: Bearer $HUI_API_KEY" \
    "$HUI_URL$path" "$@"
}

api /api/setup | jq .
api /api/selectors | jq .
thread=$(api /api/threads -H 'Content-Type: application/json' \
  --data '{"title":"API conversation"}')
thread_id=$(jq -er '.thread_id' <<<"$thread")
printf 'Thread: %s\n' "$thread_id"

receipt=$(api "/api/threads/$thread_id/submit" \
  -H 'Content-Type: application/json' \
  --data '{"parts":["Reply with one short greeting. Do not use tools."]}')
receipt_id=$(jq -er '.receipt_id' <<<"$receipt")
printf 'Receipt: %s\n' "$receipt_id"

while true; do
  operation=$(api "/api/operations/$receipt_id")
  status=$(jq -er '.status' <<<"$operation")
  case "$status" in
    preparing|running) sleep 1 ;;
    completed|suspended|failed|cancelled) break ;;
    *) printf 'Unexpected status: %s\n' "$status" >&2; exit 1 ;;
  esac
done

jq '{status, outcome, failure}' <<<"$operation"
api "/api/threads/$thread_id/transcript" | jq .
if [[ "$status" == suspended ]]; then
  api "/api/threads/$thread_id/decisions" | jq .
fi
```

### 대화에 프로젝트 지정

`GET /api/selectors`에서 `project_id`를 골라 스레드를 생성할 때 전달합니다.

```json
{"title":"Repository conversation","defaults":{"project_id":"project-main"}}
```

작업을 제출하기 전에 `GET /api/threads/{thread_id}/configuration`으로 실제 작업 디렉터리를 확인합니다.

### 진행 중인 작업 변경

- **방향 조정:** `POST /api/operations/{receipt_id}/steer`에 `{"parts":["Focus on the configuration files."]}`를 전달합니다.
- **취소:** `POST /api/operations/{receipt_id}/cancel`을 호출합니다.
- **도구 실행:** `GET /api/threads/{thread_id}/tool-executions`로 목록을 확인하고 `POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel`로 취소합니다.

### 외부 도구 실행에 응답

소유자 API의 `GET /api/threads/{thread_id}/tool-executions?kind=external&active=true`로 열린 외부 실행을 조회합니다. 각 항목에는 `external.kind`, `external.awaiting_response`, `external.arguments`가 포함됩니다.

`POST /api/threads/{thread_id}/tool-executions/{execution_id}/respond`로 질문에는 `{"status":"succeeded","value":{"answers":{"Which option?":"Option label"}}}`, 실패 보고에는 `{"status":"failed","error":"Reason"}`을 보냅니다. 성공한 응답은 활성 실행에 입력을 대기열로 전달하거나, 진행을 막고 있는 결정을 기다리거나, 대기 중인 스레드에서 새 실행을 시작합니다. 같은 정규화 응답을 반복하면 `200`을 반환합니다. 이미 처리했거나 닫은 실행에 다른 응답을 보내면 `409`를 반환합니다. 보관한 스레드는 응답을 거부합니다.

`POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel`은 에이전트를 깨우지 않고 열린 외부 실행을 즉시 닫습니다. 공유 게스트는 외부 실행을 확인하거나 처리할 수 없습니다.

## 한 번의 실행에만 적용되는 실행 환경

스레드의 저장된 설정을 바꾸지 않고 한 번의 `/submit` 호출에 실행 환경, 모델, 추론 설정을 재정의할 수 있습니다.

```json
{
  "parts": ["Review this project"],
  "environment": {
    "environment_profile_id": "environment-sandbox",
    "local_roots": ["/absolute/path/to/code"],
    "environment_bindings": [],
    "default_environment": "code"
  }
}
```

`default_environment`에는 디렉터리 별칭을 사용합니다. `/absolute/path/to/code`에서 `code`가 생성됩니다. 저장된 `workspace`, `workspace-N` 선택은 계속해서 위치 순서에 따라 로컬 폴더를 가리킵니다.

`/submit`은 선택적으로 `model_id`, `thinking`, `fast`, `reasoning_mode`도 받습니다.

### 순서가 있는 입력 본문

루트 `/submit`과 `/steer`의 `parts`에는 문자열과 업로드한 첨부 ID를 순서대로 담습니다.

```json
{
  "parts": [
    "Compare ",
    {"attachment_id": "attachment-first"},
    " with ",
    {"attachment_id": "attachment-second"}
  ]
}
```

첨부 파일은 먼저 `POST /api/threads/{thread_id}/attachments`로 업로드합니다.

## 자주 쓰는 엔드포인트

### 결정, 기록, 수명 주기

| 라우트                                          | 용도                                              |
| ----------------------------------------------- | ------------------------------------------------- |
| `GET /api/threads/{id}/decisions`               | 보류 중인 질문, 승인, 외부 도구 목록 조회         |
| `POST /api/threads/{id}/decisions`              | 결정 응답 제출                                    |
| `GET /api/threads/{id}/inputs` / `/transcript`  | 사용자 턴과 전체 메시지 기록을 페이지 단위로 조회 |
| `DELETE /api/threads/{id}?expected_version=<v>` | 대기 중인 루트 스레드를 영구 삭제                 |

### 재사용 리소스 편집

`GET/PUT /api/configuration/sources/{path}`에서 YAML 파일(예: `devices/build.yaml`, `web_providers/research.yaml`)을 읽거나 갱신합니다. 비밀 값은 `/api/auth/keys`에서 관리합니다.

### 스레드에 저장한 선택 변경

`PATCH /api/threads/{id}/configuration`으로 변경하거나 프로젝트 기본값을 미리 보고 적용합니다.

### Bot

`/api/bot/*`에서 상시 실행 Bot의 대화와 상태를 관리합니다. [Bot](bot.md)을 참고합니다.

### 수신함

`/api/inbox/*`로 에이전트가 게시한 항목을 읽고 처리합니다. [수신함 보기](webui.md#read-your-inbox)를 참고합니다. `GET /api/inbox`는 페이지 구분에 관계없이 모든 Open 항목의 전체 `unread_count`와 그룹별 `unread_by_group`을 반환합니다. 질문은 `{"group":"needs_you"}`, 결과 및 마일스톤은 `{"group":"updates"}`를 보냅니다. `POST /api/inbox/mark-read`는 선택한 그룹의 읽지 않음 표시를 지웁니다. `POST /api/inbox/mark-done`은 해당 그룹의 모든 Open 항목을 Done으로도 이동합니다. 두 메서드는 `204 No Content`를 반환하고 모든 페이지를 처리하며 다른 그룹은 변경하지 않습니다.

### 코디네이터, MCP, 호스트 도구

- **MCP 및 커넥터:** `/api/mcp/*`와 `/api/connectors/*`로 보존된 MCP 클라이언트를 확인하거나 닫고, [MCP 사용자 입력](mcp.md#human-input-from-mcp-servers)에 응답하며 OAuth 커넥터를 관리합니다.
- **호스트 파일, Git, 터미널:** 컴퓨터 공유가 켜진 상태에서 파일(`GET /api/host/files`)과 Git diff(`GET /api/host/git/diff`)를 살펴보고 터미널(`POST /api/host/terminals`)을 엽니다.

## 메모리 관측

`/api/memory/*`로 전역 및 프로젝트 메모리 파일과 자동 정리 실행을 확인합니다.
