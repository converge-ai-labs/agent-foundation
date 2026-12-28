---
title: MCP 서버
description: Harness UI에서 stdio 및 Streamable HTTP 방식으로 MCP 서버를 연결하고, OAuth DCR과 도구 필터를 설정하고, 호스트가 유지하는 연결과 사용자 입력 요청을 관리하는 방법을 알아봅니다.
---

Model Context Protocol(MCP) 서버는 세 단계로 연결합니다. 먼저 `mcp/*.yaml` 파일을 만들어 서버를 등록합니다. 이 경로는 루트 설정 파일 `a13n-harness-ui.yaml`이 있는 디렉터리를 기준으로 합니다. **Settings → Connections → MCP**에서 등록해도 됩니다. 그런 다음 에이전트나 프로젝트에서 서버를 선택하고 `a13n-harness-ui config validate`로 설정을 검증합니다.

## MCP 서버 추가

원격 서버에는 **Streamable HTTP**를, 로컬 서버에는 **stdio 명령**을 사용합니다. 다음 예시 중 하나를 골라 `mcp/`에 저장합니다.

[연동 디렉터리](https://a13n.dev/integrations/)에서 복사해 쓸 수 있는 YAML을 확인하세요. Bearer 토큰 예시와 읽기 전용 확인 절차는 [GitHub MCP 가이드](https://a13n.dev/integrations/github/)를 참고하세요(모두 영어).

```yaml title="mcp/docs.yaml — Streamable HTTP server"
schema_version: "2"
kind: mcp_server
id: mcp-docs
name: Documentation service
transport:
  url: https://mcp.example.com/mcp
  init_timeout_seconds: 20
  headers:
    Authorization:
      env: DOCS_MCP_AUTHORIZATION
```

```yaml title="mcp/local.yaml — stdio command server"
schema_version: "2"
kind: mcp_server
id: mcp-local
name: Local tools
transport:
  command: /absolute/path/to/mcp-server
  arguments: ["--readonly"]
  environment:
    API_TOKEN:
      env: LOCAL_MCP_TOKEN
```

서버를 활성화하려면 `mcp_servers: [mcp-docs]`를 에이전트 설정(`agents/*.yaml`)에 추가합니다. 프로젝트의 `defaults.mcp_servers` 또는 대화 설정에서 서버를 선택해도 됩니다. `null`은 기본값을 상속하고 `[]`는 서버를 하나도 선택하지 않습니다. **Settings → Connections**에 표준 클라이언트 형식의 JSON `{"mcpServers": {...}}`을 붙여 넣어도 됩니다.

## MCP 필드 참조

| 필드                     | 용도                                                                                                                                                                                                |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_version`, `kind` | 각각 `"2"`, `mcp_server`로 지정합니다.                                                                                                                                                              |
| `id`, `name`             | `mcp-`로 시작하는 고유 ID와 표시 이름입니다.                                                                                                                                                        |
| `transport`              | `{url, init_timeout_seconds, headers, oauth}`(HTTPS 또는 헤더 없는 루프백 HTTP)와 `{command, arguments, environment}`(호스트에서 실행) 중 하나를 사용합니다.                                        |
| `tools`                  | `null`로 설정하거나 생략하면 모든 도구를 허용합니다. `[]`는 모든 도구를 차단하고 `[exact_name, ...]`은 이름이 정확히 일치하는 도구만 허용합니다.                                                    |
| `tool_prefix`            | `true`이면 서버 ID에서 접두사를 생성합니다. 문자열로 접두사를 직접 지정할 수도 있습니다. `false`이면 원래 도구 이름을 그대로 사용합니다.                                                            |
| `object_ref_tools`       | [객체 참조 전송](../a13n-harness/capabilities.md#object-reference-transport)을 사용할 도구의 목록이나 이름 패턴입니다. 생략할 수 있습니다.                                                          |
| `expose_roots`           | 스레드에 저장된 로컬 루트 디렉터리를 공유합니다. 기본값은 stdio가 `true`, HTTP가 `false`입니다.                                                                                                     |
| `on_error`               | MCP 연결을 시작하지 못하면 `skip`(기본값)은 해당 서버를 건너뛰고, `raise`는 시작 오류를 전달합니다.                                                                                                 |
| `authority`              | 서버 지침을 어떻게 적용할지 지정합니다. `operator`(기본값)는 직접 연결 시 시스템 지침으로, `user`는 사용자 컨텍스트로, `none`은 참고 자료로 취급합니다. 리소스를 직렬화할 때는 기본값을 생략합니다. |

`authority`는 리소스 자체에 지정하거나 `mcpServers`에서 해당 서버 이름 아래에 지정합니다. WebUI에서 기존 서버를 편집하려면 **Settings → Connections**에서 서버를 선택하고 **Advanced → Server instructions** 설정을 변경합니다. 편집기에는 저장된 인증 정보가 표시되지 않으며 도구 권한도 그대로 유지됩니다.

`user` 또는 `none`을 사용하면 모델은 도구 카탈로그를 데이터로 읽고 로컬 정의 게이트(Definition Gate)를 통해 도구를 호출합니다. 대상 도구의 식별자와 실행 권한은 그대로 유지됩니다. 제공자 네이티브 MCP, 명시적인 Proxy Tool Search 그룹, Live 세션에는 `operator`가 필요합니다. 게이트를 거쳐 성공한 호출은 `tool_calls_limit`에서 두 건으로 계산됩니다. 승인할 때 원래 인수를 바꿀 수 없습니다.

MCP Roots를 사용하면 서버가 스레드에 저장된 로컬 디렉터리의 이름과 `file://` URI를 확인할 수 있습니다. 프로젝트에 속하지 않은 스레드의 로컬 디렉터리도 포함되지만 기기 바인딩은 제외됩니다. 프로젝트를 수정하면 새 스레드에 적용할 기본값만 바뀝니다. 기존 스레드에도 변경 사항을 적용하려면 **Apply Project environments**를 선택합니다.

업그레이드하면 루트 공유 여부를 따로 지정하지 않은 기존 stdio 서버에도 Roots가 전달됩니다. 명령으로 실행하는 서버에 경로를 공개하지 않으려면 `expose_roots: false`로 설정합니다. HTTP 서버의 경우 로컬 절대 경로를 공유해도 될 만큼 신뢰하는 서버에만 `expose_roots: true`를 설정합니다. 이 필드는 리소스 자체에 지정하거나 `mcpServers`에서 해당 서버 이름 아래에 지정합니다.

### 리터럴 값과 시크릿 참조

**Settings → Connections → MCP servers**에서 서버를 선택합니다. `transport.headers` 또는 `transport.environment`에서 **Environment variable** (`{env: VAR_NAME}`)을 선택하면 파일에 인증 정보를 기록하지 않습니다. **Saved value**는 파일에 평문으로 저장합니다. 행을 그대로 두면 기존 값이 유지됩니다. **Replace**로 값을 변경하거나 행을 삭제해 값을 제거합니다. 연결과 도구 선택은 별도로 저장합니다.

## 도구 이름과 접두사

WebUI에서 해당 서버의 **Advanced → Tool prefix**를 엽니다. `tool_prefix`를 YAML 서버 리소스나 `mcpServers` 항목에 설정해도 됩니다. 예를 들어 `mcp-openviking` 서버의 `write` 도구는 기본적으로 모델에 `openviking_write`라는 이름으로 표시됩니다. 이름이 비슷한 서버를 구분하려면 접두사를 직접 지정합니다. `write`를 그대로 사용하려면 \*\*None (raw names)\*\*을 선택합니다.

| 도구 이름을 입력하는 위치            | 사용할 이름                                                           |
| ------------------------------------ | --------------------------------------------------------------------- |
| 서버의 `tools` 및 `object_ref_tools` | `write`처럼 서버에서 사용하는 원래 이름입니다.                        |
| 도구 권한 규칙                       | `mcp/mcp-openviking/write`처럼 서버 ID와 원래 이름을 함께 지정합니다. |
| 에이전트의 `tools`                   | `openviking_write`처럼 모델에 표시되는 정식 이름입니다.               |

도구 검색(Tool Search) 그룹을 사용하면 그룹 이름이 자동 접두사를 대체합니다. 예를 들어 `openviking` 그룹에서 모델은 그룹 이름과 그룹 내 이름인 `write`를 조합해 도구를 호출합니다. 에이전트의 `tools` 허용 목록에는 `openviking__write`를 사용합니다. 직접 지정한 접두사가 그룹 이름과 다르면 그룹 내 도구 이름에 접두사가 유지되고, 같으면 중복을 피하기 위해 생략됩니다.

## OAuth 권한 부여

OAuth 동적 클라이언트 등록(DCR)을 지원하는 HTTPS 서버에서는 `headers`를 생략하고 `transport.oauth`를 설정합니다.

```yaml title="mcp/oauth-docs.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-oauth-docs
name: OAuth documentation service
transport:
  url: https://mcp.example.com/mcp
  oauth:
    registration: dcr
    scope: read
```

WebUI의 **Settings → Connections**에서 서버를 선택하고 **Connect**를 클릭한 다음 브라우저에서 권한 요청에 동의합니다. WebUI를 원격으로 배포했다면 `webui.allowed_origins`에 외부에서 접속할 때 사용하는 HTTPS 오리진을 정확히 지정하고 `/oauth/mcp/callback` 경로의 라우팅을 설정합니다. 같은 데이터 루트를 사용하는 WebUI와 TUI에서는 실행(Run) 간에 토큰이 자동으로 갱신됩니다.

## 연결 유지 기간과 프로토콜

- **실행별 연결과 호스트가 유지하는 연결:** 기본적으로 MCP 클라이언트는 실행마다 새 연결을 엽니다. 다음 실행에서도 연결을 재사용하려면 `mcp.host_owned_servers`에 서버 ID를 추가합니다. 이 항목은 `a13n-harness-ui.yaml`에 설정합니다. `mcp_status` 또는 WebUI의 **Connections**에서 연결 상태를 확인하거나 연결을 닫을 수 있습니다.
- **프로토콜 버전 지정:** 서버가 특정 MCP 프로토콜 버전을 요구하면 `mcp.protocol_overrides`에서 서버 ID별로 `auto`, `legacy`, `2026-07-28` 중 하나를 지정합니다.

## MCP 서버의 사용자 입력 요청

활성 MCP 서버가 양식 입력이나 URL 확인을 요청하면 Harness UI는 WebUI 또는 TUI에 대화형 입력 카드를 표시합니다. 이 카드는 도구의 iframe 외부에 표시됩니다. 양식 내용과 함께 요청을 수락하거나(`accept`), 거절하거나(`decline`), 취소할 수 있습니다(`cancel`).
