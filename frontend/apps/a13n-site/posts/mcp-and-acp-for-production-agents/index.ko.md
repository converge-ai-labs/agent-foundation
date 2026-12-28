---
title: 프로덕션 AI 에이전트에서 MCP와 ACP 활용하기
description: Python MCP 서버를 stdio 또는 Streamable HTTP로 연결하고, 도구 이름과 OAuth 자격 증명의 흐름을 추적하며, Agent Client Protocol로 코딩 에이전트를 호스팅합니다.
date: '2026-12-18'
authors: [a13n team]
---

개발자가 코딩 에이전트에 빌드 실패를 조사해 달라고 요청합니다. 에이전트에는 빌드 로그와 소스 트리, 테스트를 실행할 방법이 필요합니다. 다음 달에 코딩 에이전트를 바꾸더라도 CLI마다 빌드 시스템의 자격 증명을 다시 발급하고 싶지는 않습니다. 연동 기능을 어디에 두면 좋을까요?

빌드 조회는 **Model Context Protocol(MCP)** 서버에 두고, 호스트는 \*\*Agent Client Protocol(ACP)\*\*로 코딩 에이전트에 연결합니다. 차이는 다음 행동을 누가 결정하느냐에 있습니다. MCP 도구는 정해진 요청에 답합니다. ACP 에이전트는 프롬프트를 받아 다음 단계를 고르고 클라이언트에 진행 상황을 알립니다. 같은 프로세스가 ACP 에이전트이자 MCP 클라이언트일 수도 있습니다.

## 결과를 확인할 수 있는 도구 호출 하나부터 시작하기

MCP 서버는 작업을 처리하는 도구를 제공하고, 클라이언트가 URI로 읽을 수 있는 데이터를 리소스로 공개할 수 있습니다. URI를 알고 있는 테스트 보고서는 리소스에 잘 맞습니다. 특정 커밋의 보고서를 찾는 일은 인수가 필요하므로 도구로 제공하는 편이 좋습니다. 클라이언트가 어떤 인터페이스를 모델에 노출하는지 확인합니다. 함수 도구를 연결하는 호스트에는 호출 가능한 조회 함수가 필요합니다.

다음은 작은 Python MCP 서버입니다. 테스트 데이터에 빌드가 두 개 들어 있으므로, 같은 사용자에게 두 빌드가 모두 보이더라도 클라이언트가 올바른 커밋을 보냈는지 확인할 수 있습니다.

```python title="builds.py"
from fastmcp import FastMCP

server = FastMCP("builds")
reports = {"c17": "build 81: passed", "c18": "build 82: test_export failed"}


@server.tool
def search(commit: str) -> str:
    """Find the build report for an exact commit identifier."""
    return reports.get(commit, "No matching build")


if __name__ == "__main__":
    server.run(transport="stdio", show_banner=False)
```

FastMCP를 설치한 뒤 [Harness UI MCP 클라이언트](/docs/a13n-harness-ui/mcp/)가 이 스크립트를 시작하도록 설정합니다. 해당 환경의 인터프리터와 저장한 파일을 절대 경로로 지정합니다. 호스트가 하위 프로세스를 띄우고 표준 입력과 출력으로 프로토콜 메시지를 주고받습니다.

```yaml title="mcp/builds.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-builds
name: Build reports
transport:
  command: /absolute/path/to/python
  arguments: [/absolute/path/to/builds.py]
expose_roots: false
tools: [search]
```

대화 설정에서 `mcp-builds`를 선택합니다. `c18` 빌드를 조회해 달라고 요청하고 도구 호출과 결과를 확인합니다. 확인할 것은 `c18`을 입력했을 때 `build 82: test_export failed`가 돌아오느냐입니다. 존재하지 않는 커밋도 요청해 봅니다. 모델이 없는 빌드 대신 최신 빌드를 쓰면 엉뚱한 코드를 보고도 그럴듯한 진단을 내릴 수 있습니다.

## 도구를 발견하고 호출하기까지 이름 추적하기

이번에는 이슈 트래커도 연결합니다. 두 서버 모두 `search`를 공개합니다. 클라이언트는 도구를 발견할 때 `tools/list`로 각 서버의 목록을 가져올 수 있습니다. 호스트는 같은 이름의 두 도구를 구분하고 `tools/call`을 올바른 서버로 보내야 합니다.

위 예제에서 Harness UI는 지점마다 다음 이름을 사용합니다.

| 도구 설정 위치                       | 이름                    | 지정하는 대상              |
| ------------------------------------ | ----------------------- | -------------------------- |
| 서버의 `tools`                       | `search`                | 빌드 서버의 원래 도구 이름 |
| 에이전트의 `tools`, 기본 접두사 사용 | `builds_search`         | 모델에 표시되는 이름       |
| 도구 권한 규칙                       | `mcp/mcp-builds/search` | 권한을 확인할 서버와 작업  |

`tool_prefix`를 지정하면 모델에 표시되는 이름이 바뀝니다. 이름이 `builds`인 Tool Search 그룹을 사용하면 자동 접두사를 그룹 이름이 대신하고, 에이전트의 허용 목록에는 `builds__search`를 사용합니다. 그룹을 바꾼 뒤 도구가 사라지면 서버 목록, 에이전트 허용 목록, 권한 규칙 순으로 대조합니다. 접두사는 이름 충돌을 해결합니다. 호출을 허용할지는 권한이 결정합니다.

## Streamable HTTP로 연결 전환하기

여러 호스트에서 같은 빌드 인덱스가 필요하다면 원격 Streamable HTTP MCP 엔드포인트에서 조회를 제공할 수 있습니다. 서버 운영자는 프로세스와 빌드 데이터 접근을, 호스트는 클라이언트 연결을 관리합니다. [Harness](/docs/a13n-harness/)를 내장한 애플리케이션에서 다음 Python 선언은 기존 엔드포인트의 `search`를 선택합니다.

```python
from a13n_harness import AgentSpec

spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "id": "builds",
            "url": "https://builds.example.com/mcp",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

여기서 `local`은 **누가 호출하는지**를 나타냅니다. Harness는 클라이언트를 로컬에서 실행하고 원격 서버에 요청합니다. 실행마다 호출 주체가 달라진다면 [ContextualMCP](/docs/a13n-harness/mcp/)로 현재 컨텍스트에서 헤더를 만들 수 있습니다. 열린 클라이언트는 호출 주체와 헤더가 같은 실행에서만 재사용합니다. 계정 둘 중 하나만 읽을 수 있는 빌드를 대상으로 요청 순서를 바꿔 가며 테스트합니다. 이렇게 하면 클라이언트가 URL만 키로 사용해 캐싱하는 문제를 잡을 수 있습니다.

### Service에서 MCP 연결의 두 방향 구분하기

[Service](/docs/a13n-service/)에서 실행하는 에이전트에는 빌드 서버를 [아웃바운드 연결](/docs/a13n-service/tools/)로 등록합니다. 서버가 지원하는 방식에 맞춰 브라우저에서 동의를 받으려면 OAuth 인가 코드 흐름을, 시스템 간 접근에는 클라이언트 자격 증명 흐름을 선택합니다. Service는 연결 자격 증명과 토큰을 암호화합니다. 스레드에 붙일 비밀이 아닌 메타데이터는 `mcp_headers`를 사용합니다. `connection_tools`로 연결을 붙이고 권한을 설정합니다. 에이전트가 필요할 때 스키마를 불러오게 하려면 `tool_search`를 켭니다.

반대 방향으로는 운영자의 MCP 클라이언트에서 워크스페이스 API 키를 써서 [Service 자체](/docs/a13n-service/mcp/)의 `/api/v1/mcp/`에 질의할 수 있습니다. 이 키는 Service 작업에 대한 권한을 부여합니다. 빌드 연결의 OAuth 권한은 빌드 시스템에 대한 접근을 허용합니다. 빌드 접근 권한이 만료돼도 워크스페이스 키를 교체해서는 해결되지 않습니다.

## 조사 방향은 코딩 에이전트에 맡기기

[Harness UI](/docs/a13n-harness-ui/)에 [외부 ACP 에이전트](/docs/a13n-harness-ui/agents-and-subagents/)를 추가합니다. 이때 Harness UI는 클라이언트로서 세션을 열고, 프롬프트를 보내고, 진행 상황을 표시합니다. 외부 런타임은 `c17`과 `c18`을 비교하고 diff를 확인한 뒤 테스트 명령의 범위를 좁힐 수 있습니다. 편집기가 `a13n-harness-ui acp`를 실행하면 [역할이 뒤바뀝니다](/docs/a13n-harness-ui/agent-client-protocol/). 편집기가 클라이언트가 되고 Harness UI가 에이전트를 제공합니다.

두 프로토콜은 `harness-host` MCP 브리지에서 만납니다. 세션을 설정할 때 외부 에이전트는 호스트가 준비한 도구를 발견할 수 있습니다. 브리지를 통한 호출은 프롬프트가 진행 중일 때만 가능합니다. 호스트는 현재 실행을 기준으로 도구를 확인하고, 필요한 승인을 처리한 뒤 실행합니다. 따라서 설정 시점에 캐시한 카탈로그에는 다음 실행에서 호출할 수 없는 이름이 포함될 수 있습니다.

한 가지 실행 경로를 더 고려해야 합니다. 로컬에서 시작한 ACP 실행 파일은 Full Control 호스트에서 동작하며 브리지 전용 변수를 제외한 호스트 환경을 상속합니다. 자체 셸이나 자격 증명을 갖춘 CLI는 브리지 밖에서도 동작할 수 있습니다. 이 경로에는 신뢰할 수 있는 실행 파일만 사용하고, 상속하는 환경에 빌드 시크릿을 넣지 않습니다. 접근 권한을 주기 전에는 [명령이 실제로 실행되는 위치](/blog/ko/where-agents-run-their-commands/)를 확인합니다.

## 한쪽만 바꿔 경계 검증하기

빌드 서버는 그대로 두고 코딩 에이전트를 교체합니다. 두 에이전트에 `c18`을 진단해 달라고 요청합니다. 에이전트마다 테스트 순서는 다를 수 있으니 커밋 인수, 호출 주체, 반환된 빌드 ID를 비교합니다. 이번에는 에이전트를 고정하고 빌드 접근 권한을 회수합니다. 다음 조회가 해당 주체의 권한으로 실패하고 에이전트가 근거를 확보하지 못했다고 알리는지 확인합니다. 이 두 테스트를 통해 조사 과정의 어느 부분을 독립적으로 바꿀 수 있는지 알 수 있습니다.

[MCP, Agent Skills, ACP의 경계 선택하기(영어)](/blog/mcp-vs-skills-vs-acp/)는 두 프로토콜의 경계를 `SKILL.md`에 담은 작업 절차와 함께 비교합니다.
