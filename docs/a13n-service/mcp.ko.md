---
title: MCP로 Service 관리하기
description: Claude Code, Cursor 또는 사용자 지정 MCP 클라이언트를 Service의 기본 제공 MCP 엔드포인트에 연결해 워크스페이스 리소스를 조회·설정하고 실행 문제를 진단합니다.
---

MCP를 지원하는 클라이언트를 Service에 연결하면 워크스페이스 리소스를 관리하고 실행을 살펴볼 수 있습니다. 먼저 에이전트 목록을 조회하거나 설치된 문서를 검색해 보세요. 같은 연결에서 리소스를 읽고, 반환된 ETag로 해당 리소스를 업데이트할 수 있습니다.

## 워크스페이스 키로 연결하기

API를 제공하는 Service 프로세스(`control` 또는 `all`), 접근 가능한 URL, 그리고 필요한 작업 권한을 가진 [워크스페이스 API 키](identity.md#api-keys)가 필요합니다. 워커 전용 프로세스는 MCP를 제공하지 않습니다.

1. 클라이언트에서 **Streamable HTTP** MCP 연결을 추가합니다.
2. URL은 Service 오리진에 `/api/v1/mcp/`를 붙여 설정합니다.
3. 워크스페이스 키를 클라이언트의 시크릿 저장소에 보관하고 Bearer 토큰으로 헤더에 담아 보냅니다.
4. 연결한 뒤 사용 가능한 도구를 확인합니다. `search_documents` 또는 에이전트 목록 조회 도구를 호출해 연결을 확인합니다.

다음 연결 정보를 클라이언트의 설정 형식에 맞게 작성하고 예시 키를 실제 키로 바꿉니다.

```json
{
  "url": "https://service.example.com/api/v1/mcp/",
  "headers": {"Authorization": "Bearer REPLACE_WITH_WORKSPACE_KEY"}
}
```

도구 검색과 호출은 연결 헤더에 담긴 워크스페이스 API 키로만 인증합니다. 브라우저 쿠키는 거부하며, 시크릿은 연결 헤더에 넣습니다. 키의 워크스페이스 범위와 권한은 그대로 적용됩니다. `X-Workspace-ID`를 지정한다면 키와 같은 워크스페이스를 가리켜야 합니다.

프록시 뒤에 배포한다면 `server.public_url`을 외부에서 접근 가능한 Service URL로 설정하고 외부에 공개된 Host를 그대로 전달합니다. MCP는 Host와 Origin을 설정된 인그레스와 대조합니다. 요청은 무상태이므로 레플리카에 MCP 세션 고정이나 별도의 Service 런타임이 필요하지 않습니다.

## MCP로 할 수 있는 작업

작업에 맞는 전송 방식을 선택합니다.

| 작업                                                                                      | 전송 방식                                                                |
| ----------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| 에이전트, 리비전, 모델, 공급자, 스킬, 연결, 환경, 메모리, 에셋 메타데이터, 웹훅 구독 관리 | MCP                                                                      |
| 스케줄 설정, 예정 시각 미리 보기, 활성화·일시 중지·보관, 수동 실행, 트리거 기록 조회      | MCP. [스케줄](schedules.md) 참고                                         |
| 세션, 스레드, 받은 편지함 항목, 실행, 시도, 표시 콘텐츠, 사용량, 트레이스, 스팬 조회      | MCP                                                                      |
| 발견 사항 제출, 발견 사항 또는 분석 기록 조회                                             | MCP. [실행 문제](inspect-runs.md#find-and-improve-execution-issues) 참고 |
| 번들 문서 검색                                                                            | MCP `search_documents`                                                   |
| 에이전트에 입력 제출, 실행 재개·취소·대기, 실시간 출력/SSE 구독                           | 직접 HTTP 호출                                                           |
| 파일 및 원시 바이너리 콘텐츠 업로드·다운로드                                              | 직접 HTTP 호출                                                           |
| 조직, 구성원, 권한 관리 및 브라우저 로그인과 OAuth 흐름                                   | 직접 HTTP 호출                                                           |
| 발견 사항 검토, Finding Agent 준비 또는 분석 시작                                         | 직접 HTTP 호출                                                           |

정확한 도구 이름과 스키마는 사용 중인 배포에서 검색합니다. 도구는 배포에서 통합한 OpenAPI의 작업 중 MCP에 명시적으로 허용한 작업에 해당합니다. 허용된 Distribution 확장도 포함됩니다. 도구 이름은 작업 ID에서 가져오며, 새 HTTP 경로도 명시적으로 허용해야 표시됩니다. MCP를 사용해도 추가 권한이나 승인 권한이 생기지 않습니다. 예를 들어 구독을 관리하려면 여전히 워크스페이스 `admin` 권한이 필요합니다.

## 리소스 조회 및 업데이트하기

편집할 수 있는 독립형 메모리로 연습합니다.

1. 메모리를 조회하고 업데이트하는 도구를 찾습니다.
2. ID로 메모리를 조회합니다. `body.id`와 `headers.etag`의 값을 따옴표까지 그대로 보관합니다.
3. 업데이트 도구를 호출합니다. ID를 전달하고 ETag를 `expected_version`으로, 변경 사항을 `request_body`에 넣습니다.
4. 메모리를 다시 조회하고 저장된 가이드를 확인합니다.

예를 들어 다음 인수로 업데이트하면 배포의 기본 가이드를 다시 상속하게 됩니다. 두 자리표시자를 모두 조회 응답의 값으로 바꿉니다.

```json
{
  "memory_id": "mem_REPLACE_WITH_RETURNED_ID",
  "expected_version": "mem_REPLACE_WITH_RETURNED_ID:1",
  "request_body": {"guide": null}
}
```

경로와 쿼리 인수는 HTTP의 이름을 그대로 사용합니다. 헤더 인수에는 소문자 snake_case를 사용합니다. 예를 들어 `Idempotency-Key`는 `idempotency_key`가 됩니다. `If-Match` 사전 조건은 `expected_version`에 `{id}:{version}`(모델의 경우 `{key}:{version}`) 형식으로 전달합니다. 따옴표 유무는 상관없습니다. HTTP 헤더 이름을 그대로 쓴 인수는 더 이상 받지 않습니다. 알 수 없는 인수를 보내면 허용되는 이름을 나열하는 오류가 반환됩니다.

JSON 본문은 `request_body` 안에 넣습니다. 본문 생략, 빈 객체, 명시적인 `null`은 각각 의미가 다릅니다. 스케줄의 `enable` 명령처럼 빈 객체만 받는 작업에서는 본문을 생략해도 됩니다. 이 경우 `{}`를 전송합니다.

API 도구 결과에는 `status`, `headers`, 그리고 변경하지 않은 JSON `body`가 포함됩니다. 헤더에 `etag`, `x-request-id`, `retry-after`가 있다면 소문자 이름으로 들어갑니다. 본문이 없는 `204` 응답에는 `body: null`이 들어갑니다. 페이지네이션 정보는 `body`에 유지됩니다. HTTP 실패는 동일한 Service 오류 응답 형식을 담은 도구 오류가 됩니다.

`expected_version`이 없으면 `428`, 버전이 오래되었으면 `412`를 반환합니다. 재시도하기 전에 변경된 리소스를 다시 읽고 수정 내용을 맞춥니다. MCP는 쓰기 요청을 재시도하거나 멱등성 키를 생성하지 않습니다. 응답을 받지 못했다면 리소스를 조회해 쓰기가 반영됐는지 확인합니다.

## 실패한 실행 조사하기

1. 실행 조회 도구를 찾아 ID로 실행을 조회합니다. 먼저 실행 ID를 찾아야 한다면 세션 또는 스레드를 조회합니다.
2. 시도와 표시 콘텐츠를 읽고 실행이 어디에서 중단됐는지 확인합니다. 실패한 시도가 포함되어 있어도 실행 자체는 복구되었을 수 있으므로 실행 상태도 확인합니다.
3. 실행의 트레이스와 스팬을 조회해 진단에 필요한 정보를 확보합니다. 운영자에게 도움을 요청할 때는 실행 ID와 관련 오류를 함께 전달합니다.

이러한 조회에는 HTTP와 동일한 워크스페이스 권한, 테넌트별 필터링, 민감 정보 가림 처리가 적용됩니다. 작업을 재개하거나 취소하려면 HTTP를 직접 호출하고, 실시간 출력을 보려면 SSE를 사용합니다. 진단 필드는 [모니터링](monitoring.md#troubleshoot-a-request-or-run)을 참고하세요.

## 설치된 문서 검색하기

`search_documents`를 호출할 때 검색어, 1~10 사이의 `limit`, `language`(기본값 `en`, 또는 `zh-CN`)를 전달합니다.

```json
{"query": "upload skill", "limit": 3, "language": "en"}
```

결과에서 설치된 버전, 원본 문서, 제목 경로, 원본 줄 번호, 텍스트 발췌를 확인합니다. `truncated`는 일부 검색 결과나 발췌문이 생략됐다는 뜻입니다. `results` 배열이 비어 있으면 일치하는 결과가 없습니다. 검색 결과의 범위가 너무 넓으면 키워드를 구체화합니다.

검색은 설치된 Service 릴리스에 번들된 문서 제목, 섹션 제목, Markdown을 대상으로 오프라인에서 실행합니다. 모델이나 웹 검색이 필요하지 않습니다. `docs/a13n-service/` 바깥으로 연결되는 링크는 다른 버전의 문서를 가리킬 수 있습니다. 번들에는 API 레퍼런스의 시작 페이지가 들어 있지만, 웹사이트에서 자동으로 생성하는 개별 작업 페이지는 포함되지 않습니다. 전체 HTTP 스키마는 배포의 `/api/v1/openapi.json`에서 확인합니다.

## HTTP로 업로드 및 다운로드하기

스킬을 가져올 때 ZIP 바이트는 HTTP로 보내고 JSON 리소스 작업에는 MCP를 사용합니다. 클라이언트에는 자체 HTTP 또는 셸 실행 기능과 필요한 권한이 있는 키가 있어야 합니다.

`A13N_SERVICE_URL`에는 Service 오리진을, `A13N_API_KEY`에는 워크스페이스 키를, `UPLOAD_KEY`에는 이번 업로드에 사용할 새 키를 설정합니다. 재시도할 때도 같은 업로드 키를 사용하므로 보관합니다. 유효한 로컬 [스킬 패키지](skills.md#add-a-skill) `release-notes.zip`을 준비한 뒤 실행합니다.

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: $UPLOAD_KEY" -F file=@release-notes.zip
```

응답의 `upload_id`를 확인하고, 검색한 스킬 생성 MCP 도구에 전달합니다.

```json
{"request_body": {"source": {"kind": "upload", "upload_id": "upl_REPLACE_WITH_UPLOAD_ID"}}}
```

리비전을 다운로드하려면 `SKILL_ID`와 `REVISION_ID`에 응답으로 받은 식별자를 각각 설정합니다. 원본 ZIP을 덮어쓰지 않는 출력 파일명을 선택합니다.

```sh
curl --fail-with-body \
  "${A13N_SERVICE_URL%/}/api/v1/skills/$SKILL_ID/revisions/$REVISION_ID/content" \
  -H "Authorization: Bearer $A13N_API_KEY" -o downloaded-release-notes.zip
```

업로드 한도와 메시지 첨부 파일은 [업로드 및 에셋](files-and-webhooks.md#uploads)을 참고하세요.

## HTTP로 에이전트를 실행하고 결과 확인하기

MCP로 에이전트를 선택하고 HTTP로 에이전트에 입력을 보냅니다. `AGENT_ID`에는 선택한 에이전트의 ID를, `MESSAGE_KEY`에는 이번 메시지에 사용할 새 키를 설정합니다. 워크스페이스 키에는 실행 권한이 있어야 합니다. `MESSAGE_KEY`는 동일한 제출 요청을 재시도할 때만 재사용합니다.

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$AGENT_ID\",\"input\":{\"content\":[{\"type\":\"text\",\"text\":\"Summarize these notes.\"}]}}"
```

`thread.id`와 `entry.id`를 각각 `THREAD_ID`와 `ENTRY_ID`로 보관합니다. 입력이 대기열에 있는 동안 응답의 `run`은 null일 수 있습니다. `assigned_run_id`에 실행 ID가 나타날 때까지 항목을 조회한 뒤, 해당 ID를 `RUN_ID`에 설정하고 실행을 조회합니다.

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"
```

`assigned_run_id`는 해당 받은 편지함 항목을 처리하는 실행의 ID입니다. 실행 상태가 확정되고 항목이 `consumed` 상태가 될 때까지 해당 실행을 폴링합니다. `completed`이면 `output`을 읽습니다. `waiting`이면 요청된 답변, 승인 또는 도구 결과를 확보하고 명시적으로 실행을 재개합니다. `failed`와 `cancelled`는 각각 별도로 처리합니다. 후속 입력과 재개는 후속 실행을 만들 수 있으므로 대화 내내 각 받은 편지함 항목과 그 항목에 할당된 실행을 추적합니다. 클라이언트 연결이 끊겨도 실행은 계속됩니다.

실시간 출력을 보려면 [세션 스트림](stream-and-read-results.md#follow-a-session-stream)을 구독합니다. 전체 HTTP 워크플로와 SDK 옵션은 [애플리케이션 연동](connect-application.md)을 참고하세요.

## 내부 에이전트 도구

[내부 플랫폼 도구 레퍼런스](platform-tools.md#internal-agent-tools)를 참고하세요.

## 도구 이름과 접두사

Console의 연결 설정 화면에서 **Tool prefix**(API: `config.tool_prefix`)를 사용합니다. **Automatic**은 저장할 때 연결 이름에서 접두사를 만듭니다. 같은 공급자의 계정을 구분하려면 사용자 지정 접두사를 설정하고, 도구의 원래 이름을 유지하려면 \*\*None (raw names)\*\*를 선택합니다. 에이전트에 새로 추가한 연결은 기본적으로 연결 설정을 상속하며, 에이전트 리비전을 게시하면 적용된 접두사가 고정됩니다.

직접 노출된 도구나 네이티브 탐색으로 찾은 도구는 `openviking_write`와 같은 이름을 사용합니다. 자동 프록시 Tool Search에서는 `openviking`이 그룹 이름이고 `write`가 그룹 내 이름입니다. 그룹을 수동 설정하면 그룹 이름이 상속된 접두사를 대체합니다. 사용자 지정 접두사는 그룹 이름과 다를 때만 유지합니다.

연결 선택 설정의 `tools`와 `permissions` 맵, 그리고 `config.object_ref_tools`에는 서버 원래 이름인 `write`를 사용합니다. 접두사를 설정해도 권한 식별자 `mcp/<connection-id>/write`는 그대로 유지됩니다.
