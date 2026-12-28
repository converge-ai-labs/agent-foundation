---
title: 도구 및 연결
description: 내장 기능을 추가하고, 원격 Model Context Protocol(MCP) 서버를 연결하고, OAuth 인증과 동적 도구 검색을 설정합니다.
---

Service의 에이전트는 **내장 도구 모음**, **플랫폼 도구**, **연결**(원격 MCP 서버 및 Composio SaaS 커넥터)을 통해 환경, 웹, 외부 시스템을 사용합니다.

## 내장 도구 모음

`GET /api/v1/toolsets`에서 사용 가능한 도구 모음과 스키마를 확인합니다. 도구 모음은 에이전트 리비전별로 활성화합니다.

| 도구 모음  | 기능                                                                                         | 전제 조건                                                         |
| ---------- | -------------------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| `files`    | 워크스페이스 파일을 살펴보고 검색, 읽기, 편집합니다.                                         | 마운트된 [환경](environments.md)(기본 활성화)                     |
| `shell`    | 명령을 실행하고 프로세스를 관리합니다.                                                       | 마운트된 [환경](environments.md)(기본 활성화)                     |
| `computer` | 데스크톱 화면을 캡처하고 포인터, 키보드, 접근성 기능을 사용합니다.                           | 데스크톱 기능이 활성화된 샌드박스 템플릿                          |
| `web`      | `search`, `scrape`, `fetch`, `download`를 사용합니다.                                        | 검색 및 스크래핑에는 모델 자체 기능 또는 Web 공급자가 필요합니다. |
| `memory`   | 연결된 Memory Space를 읽고 갱신합니다.                                                       | 연결된 [메모리](memory.md)                                        |
| `assets`   | 환경 파일을 워크스페이스의 에셋 저장소에 게시합니다.                                         | 에이전트 리비전에서 활성화                                        |
| `browser`  | 매니지드 Chromium [브라우저](browsers.md) 또는 직접 연결한 Chromium 브라우저를 자동화합니다. | 스레드에 브라우저 바인딩                                          |

## 플랫폼 도구

**Tools → Platform tools**에서 필요한 그룹(`agents`, `models`, `connections`, `skills`, `environment_templates`, `schedules`, `providers`, `execution`)을 활성화합니다. 에이전트는 호출자의 권한 범위에서 워크스페이스 리소스를 조회하거나 관리할 수 있습니다. 조회는 기본적으로 `allow`이며, 변경 작업은 승인을 요청합니다.

**Advanced → Tool availability** 아래의 **Platform tools**는 선택한 모든 플랫폼 도구 모음의 검색 방식을 제어합니다. **Discover tools on demand → Group by source**를 선택하면 활성화된 도구가 있는 도구 모음마다 별도의 검색 그룹이 생깁니다. Agents와 Models처럼 관련 있는 도구 모음을 한 그룹으로 묶으려면 **Custom groups**를 선택합니다. API에서는 `tool_search.groups.<name>.platform_groups`에 `["agents", "models"]`와 같이 도구 모음 키를 지정합니다.

내장 Agent Composer는 **Group by source**를 사용해 필요할 때 플랫폼 도구 정의를 불러옵니다. 기존 워크스페이스에서 이 설정을 적용하려면 Composer의 후보 리비전을 기본 리비전으로 지정합니다.

## 웹 검색 및 스크래핑

에이전트의 `web` 도구 모음에서 `search`와 `scrape`의 `backends` 목록을 호출 우선순위대로 설정합니다. 모델 공급자를 우선 사용하려면 `"native"`를 맨 앞에 둡니다. 실시간 웹 접근은 기본적으로 `true`이며, 캐시된 결과만 사용하려면 `native.external_web_access: false`를 설정합니다. 호스트에서 실행하거나 대체 백엔드로 사용하려면 **Providers → Add provider**에서 등록한 Web 공급자(Tavily, Brave Search, Firecrawl, Exa 등)의 ID를 추가합니다.

```json
{
  "toolsets": {
    "web": {
      "enabled": true,
      "tools": {
        "search": {
          "enabled": true,
          "config": {"backends": ["native", "wprov_search_123"], "max_results": 5}
        },
        "fetch": {"enabled": true}
      }
    }
  }
}
```

## 연결

공유 원격 Streamable HTTP MCP 서버나 SaaS 커넥터를 **Connections → New connection** 또는 `POST /api/v1/connections`로 등록합니다. 등록에는 `write` 권한이, 연결 사용에는 `run` 권한이 필요합니다.

```json
{
  "type": "mcp",
  "name": "Internal Knowledge Base",
  "auth": "bearer",
  "config": {
    "url": "https://mcp.internal.corp/v1",
    "tools": ["query_handbook", "search_docs"]
  },
  "credential": {"token": "secret_mcp_token_xyz"}
}
```

- 연결 메뉴에서 **Archive**를 선택하면 기본 목록과 새 에이전트의 연결 선택 목록에서 해당 연결이 숨겨집니다. 기존 에이전트와 이벤트 구독은 계속 해당 연결을 사용할 수 있습니다. **Status → Archived**에서 연결을 찾은 다음 **Unarchive**를 선택하면 다시 표시됩니다.
- **인증 방식:** `none`, `bearer`, `headers`, `oauth` 중에서 선택합니다. `oauth`는 브라우저를 통한 `authorization_code` 방식과 M2M용 `client_credentials` 방식을 지원하며, 토큰을 자동으로 갱신합니다. `POST /api/v1/connections/{id}/test`로 연결 상태를 점검하고 `GET /api/v1/connections/{id}/tools`로 도구 스키마를 확인합니다.
- **서버 지침:** API에서 `config.authority`를 설정하거나 Console의 **New connection** 또는 **Details**에서 **Server instructions**를 선택합니다. `operator`(System, 기본값)는 직접 연결에 시스템 지침을 적용하고, `user`는 사용자 수준의 컨텍스트를 전달합니다. `none`은 지침으로 적용할 권한 없이 참고 데이터만 전달합니다. 필요할 때 불러오는 도구 검색 그룹은 검색 결과에 `operator` 텍스트를 포함합니다. 설정을 변경해도 인증 정보와 도구 권한은 유지됩니다. `user` 또는 `none`을 사용하면 모델은 도구 카탈로그를 데이터로 읽고 로컬 정의 게이트(Definition Gate)를 통해 도구를 호출합니다. 대상 도구의 식별자와 실행 권한은 그대로 유지됩니다. 제공자 네이티브 MCP, 명시적인 Proxy Tool Search 그룹, Live 세션에는 `operator`가 필요합니다. 게이트를 거쳐 성공한 호출은 `tool_calls_limit`에서 두 건으로 계산됩니다. 승인할 때 원래 인수를 바꿀 수 없습니다.
- **에이전트에 바인딩:** `connection_tools`에 항목을 추가하고 기본 `permission`(`"ask"`, `"allow"`, `"deny"`)과 도구별 `permissions` 재정의 값을 지정합니다. 비밀 정보가 아닌 세션별 헤더는 `mcp_headers`로 전달합니다. 연결을 비활성화하면 이후 호출은 즉시 차단됩니다.
- **대규모 카탈로그에서 도구 검색:** 에이전트에 `tool_search`를 설정하면 필요할 때 도구 스키마를 불러옵니다. `{"mode": "native", "sources": {}}`를 사용하거나 용도별 `groups`에 `connections`와 `capabilities`를 매핑합니다. 대화형 도구 UI는 [MCP Apps 임베드하기](mcp-apps.md)를 참조합니다. 자동 Proxy Tool Search는 이러한 연결을 그룹에서 제외하고 기존 도구 접두사를 유지합니다.

### Composio 연결

워크스페이스 설정에서 `composio` 커넥터 공급자를 추가합니다. 연결할 SaaS 앱(Jira, Slack, GitHub, Google Drive 등)의 연결을 생성하고, 브라우저에서 호스팅된 OAuth 인증 절차를 완료한 다음 `connection_tools`에 연결을 추가합니다.

### 추천 MCP 서버

[연동 디렉터리](https://a13n.dev/integrations/)에서 설정 예시를 확인하거나, [GitHub MCP 가이드](https://a13n.dev/integrations/github/)에 따라 Bearer 토큰을 설정하고 풀 리퀘스트 읽기 권한을 확인하세요(모두 영어).

운영자는 `service.toml`을 통해 Console에 추천 MCP 엔드포인트를 미리 등록할 수 있습니다.

```toml title="service.toml"
[[providers.mcp_servers]]
key = "internal-handbook"
name = "Enterprise Handbook"
description = "Internal company wiki and documentation search"
url = "https://mcp.internal.corp/handbook"
auth = "oauth"
```

## 백엔드에서 도구 호출하기

Console에서 **Workspace settings → Service accounts**를 열고 계정을 선택한 다음 **Connection access**에서 애플리케이션에 필요한 연결의 체크박스를 선택합니다. 연결이 완료되어 사용 중이고 보관 처리되지 않은 항목이 목록에 표시됩니다. 이름이 같은 연결은 ID, 생성 시각, **Details** 링크로 구분합니다. 변경 사항은 즉시 적용되며 쓰기 도구를 포함해 해당 연결이 제공하는 모든 도구에 적용됩니다. 직접 접근 권한을 취소하려면 체크박스를 해제합니다. 기존 배포에서 개별 도구에 부여한 접근 권한은 **Configured tools only**로 표시되며, 연결 설정을 변경할 때까지 원래 범위를 유지합니다.

해당 계정의 워크스페이스 API 키를 사용합니다. 키에 `run` 권한이 있어야 하며, 연결이 해당 도구를 노출해야 합니다. `POST /api/v1/connections/{connection_id}/tools/{tool_name}/execute`에 `{"arguments":{"project_id":"123"}}`와 같은 JSON 본문을 보냅니다. Control이 업스트림 인증 정보를 제공합니다.

요청당 도구를 한 번 실행하고 호출 ID와 상태를 반환합니다. 성공한 Composio 응답은 공급자 결과를 `result.data`에 담습니다. MCP의 구조화된 결과와 콘텐츠 블록은 각각 `result.data`와 `result.content`에 들어 있습니다. 결과가 8 MiB를 초과하면 `result_too_large`를 반환합니다. 호출 ID로 실행 로그를 찾을 수 있습니다. Control은 식별자, 도구 이름, 상태, 사유를 기록하며 인수와 결과는 기록하지 않습니다. 같은 요청을 다시 보내면 새 호출이 시작됩니다. 쓰기 작업의 결과를 알 수 없으면 다시 요청하기 전에 외부 시스템에서 반영 여부를 확인합니다.
