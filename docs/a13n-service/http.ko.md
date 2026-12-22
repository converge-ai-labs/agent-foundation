---
title: HTTP 규칙
description: Service HTTP API의 인증 헤더, 워크스페이스 라우팅, Idempotency-Key를 통한 요청 재처리, ETag 조건부 업데이트, 커서 페이지네이션, 구조화된 오류 형식을 설명합니다.
---

Service의 모든 JSON API 경로는 `/api/v1` 아래에 있습니다. OpenAPI 스키마는 `/api/v1/openapi.json`, 대화형 탐색기는 `/api/v1/docs`에서 확인할 수 있습니다. 요청 본문에 알 수 없는 필드가 있으면 요청을 거부합니다. 타임스탬프는 RFC 3339 형식을 따르며, 리소스 ID에는 종류를 나타내는 접두사(`ws_`, `ap_`, `sk_`, `sess_`, `thread_`, `run_`)가 붙습니다. 모델은 `key`를 사용합니다.

## 인증

`A13N_SERVICE_URL`에는 배포의 기본 URL(예: `https://service.example.com`)을, `A13N_API_KEY`에는 워크스페이스 [API 키](identity.md#api-keys)를 설정합니다. 키는 Bearer 토큰으로 보냅니다.

```sh
curl -i "${A13N_SERVICE_URL%/}/api/v1/agents" -H "Authorization: Bearer $A13N_API_KEY"
```

로그인 쿠키(`/api/v1/auth/login`)를 사용하는 브라우저 클라이언트는 `GET`·`HEAD`·`OPTIONS` 이외의 요청에 `X-CSRF-Token`을 포함해야 합니다. 요청의 `Origin`은 `server.public_url`과 일치해야 합니다. 계정 관리, 키 발급, 초대에는 로그인 세션이 필요합니다.

### 워크스페이스

- **API 키:** 키에 연결된 워크스페이스가 자동으로 선택되므로 별도 헤더가 필요 없습니다.
- **로그인 세션:** 워크스페이스 범위의 경로(`/agents`, `/threads`, `/runs` 등)를 호출할 때 `X-Workspace-ID: ws_...`를 보냅니다.

## 동시성 제어

조건부 쓰기에서는 다른 사용자의 변경 사항을 덮어쓰지 않도록 `If-Match`를 사용합니다.

1. `GET`으로 리소스를 조회하고 응답의 `ETag` 헤더를 따옴표까지 복사합니다.
2. `PATCH` / `PUT` / `DELETE` 요청에 `If-Match: "<id>:<version>"`을 넣습니다. 생략하면 `428 precondition_required`, 버전이 오래되었으면 `412 precondition_failed`가 반환됩니다. 재시도하기 전에 리소스를 다시 조회합니다.

```sh
ETAG='"ap_example:1"'
curl -i -X PATCH "${A13N_SERVICE_URL%/}/api/v1/agents/ap_example" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $ETAG" \
  -d '{"description": "Answers billing questions"}'
```

스레드 수신함을 편집하거나 환경 또는 메모리 마운트를 변경할 때는 **스레드의** ETag를 사용합니다. 모델의 ETag에는 ID 대신 모델 키가 들어갑니다.

메모리, Memory Space, 독립형 메모리 정리 정책의 조회 응답에는 `Cache-Control: no-store`가 포함됩니다. 설정을 변경할 때는 응답의 `ETag`를 사용합니다. 태그가 그대로여도 파일 사용량과 스케줄러 진행 상황은 바뀔 수 있으므로 이 값이 필요할 때는 다시 조회합니다.

## 멱등 요청

`/threads`, `/threads/{id}/inbox`, `/runs/{id}/fork`, `/runs/{id}/resume`, `/schedules`, `/schedules/{id}/dispatch`, `/finding-analyses`, `/uploads`에 `POST` 요청을 보낼 때는 고유한 `Idempotency-Key`(눈에 보이는 ASCII 문자 1~512개)를 포함합니다. 응답을 받지 못했을 때 안전하게 재시도할 수 있도록 키와 본문을 그대로 보관합니다. 동일한 요청을 다시 보내면 `200`, 같은 키로 다른 페이로드를 보내면 `409`와 `idempotency_key_reused`가 반환됩니다.

## 페이지네이션, 스트림, 오류

- **커서 페이지네이션:** `limit`(`1`~`100`, 기본값 `50`)을 지정합니다. `next_cursor`가 `null`이 될 때까지 동일한 쿼리 필터를 유지하면서 반환된 `next_cursor`를 사용해 다음 페이지를 조회합니다.
- **SSE 스트림:** `GET /api/v1/sessions/{session_id}/stream`을 구독하거나([스트림 구독 절차](stream-and-read-results.md#follow-a-session-stream)), 범위를 제한해 일부만 읽습니다([대용량 API 결과 읽기](reading-api.md)).
- **오류:** `error.code`에 따라 분기합니다(`invalid_argument` 400, `unauthenticated` 401, `forbidden` 403, `not_found` 404, `already_exists` / `conflict` 409, `precondition_failed` 412, `payload_too_large` 413, `disabled` 422, `precondition_required` 428, `rate_limited` 429 및 `Retry-After`, `internal` 500, `unavailable` 503). 문제를 진단할 수 있도록 `X-Request-Id`(`error.request_id`)를 보관합니다.
