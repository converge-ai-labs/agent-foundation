---
title: Harness UI에 ACP 클라이언트 연결하기
description: Zed나 JetBrains에서 Harness UI를 ACP v1 에이전트로 사용하거나, 다른 프로그램에서 stdio를 통해 대화형 승인 없이 실행합니다.
---

`a13n-harness-ui acp`는 macOS, Linux, Windows에서 `stdin`과 `stdout`을 통해 [Agent Client Protocol(ACP)](https://agentclientprotocol.com/) v1을 제공합니다. 로컬 Harness UI 설정을 사용하며 스레드는 SQLite에 영속적으로 저장합니다. 진단 메시지는 `stderr`로 보냅니다.

## 편집기 연결

macOS 또는 Linux에서는 `command -v a13n-harness-ui`, Windows PowerShell에서는 `(Get-Command a13n-harness-ui).Source`로 실행 파일의 절대 경로를 찾습니다. 편집기의 `PATH`가 달라도 절대 경로를 사용하면 실행 파일을 찾을 수 있습니다.

Zed에서는 설정에 사용자 지정 에이전트를 추가합니다.

```json
{
  "agent_servers": {
    "Harness UI": {
      "type": "custom",
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

JetBrains AI Assistant에서 `~/.jetbrains/acp.json`으로 클라이언트를 구성하는 경우에는 사용자 지정 ACP 에이전트를 추가합니다.

```json
{
  "agent_servers": {
    "Harness UI": {
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

클라이언트에서 **Harness UI**를 선택합니다. 클라이언트가 **Set up Harness UI**를 제공하면 이 항목을 선택해 터미널에서 모델을 연결하고 에이전트를 설정한 뒤 세션을 다시 시도합니다. 직접 `a13n-harness-ui acp --setup`을 실행하거나 [Harness UI 설정 가이드](setup.md)를 따를 수도 있습니다. 설정 후 짧은 프롬프트를 보냅니다. 대화형 모드에서 Harness UI는 도구 실행 승인 요청을 편집기에 전달합니다. **Allow once** 또는 **Reject once**로 이번 호출만 결정하며 저장된 권한 규칙은 유지합니다.

다른 설정 트리를 선택하려면 전역 플래그를 `acp` 앞에 전달합니다.

```json
"args": ["--config", "/absolute/path/to/a13n-harness-ui.yaml", "acp"]
```

`acp`와 `acp --setup`은 모두 전역 플래그 `--config`, `--data-root`, `--no-update-check`를 받습니다. 편집기와 초기 설정에 같은 설정 경로와 데이터 경로를 사용하세요. `acp` 앞에 `--agent`, `--environment-mode`, `--environment-profile`을 지정하면 새 세션의 기본값을 설정할 수 있습니다. 세션을 다시 열면 저장된 에이전트를 사용합니다. 스레드는 ACP로 선택하며 `--thread`와 `--resume`은 지원하지 않습니다.

## 다른 프로그램에서 실행

`stdin`과 `stdout`을 파이프에 연결해 `a13n-harness-ui acp --unattended`를 시작하고, 그 파이프에 ACP v1 클라이언트를 연결합니다. 진단은 `stderr`에서 읽습니다.

1. `initialize`를 호출합니다.
2. `session/new`에 워크스페이스의 절대 `cwd`를 전달하거나, `session/resume`에 기존 세션 ID와 저장된 첫 번째 로컬 루트를 전달합니다. 재개에 실패하면 새 세션을 만들지 않고 오류를 반환합니다.
3. `session/prompt`를 보내고 응답을 기다리는 동안 실시간 `session/update` 알림을 처리합니다. 활성 턴을 중지하려면 `session/cancel`을 사용합니다. 스트리밍 텍스트를 최종 답변으로 사용하기 전에는 프롬프트의 종료 결과를 기다립니다.

`auth/status`로 로컬 인증 정보를 확인합니다. `session/options`는 외부 에이전트를 시작하지 않고 에이전트, 실행 환경, 모델 선택지를 보여 줍니다. `configOptions`에서는 `agent`와 필요한 경우 `environment`를 먼저 선택한 다음 모델을 설정하세요. 외부 ACP 에이전트에는 Full Control과 별도 로그인이 필요합니다. 세션이 유휴 상태일 때 `session/set_config_option`으로 변경 내용을 저장할 수 있습니다.

`session/new`, `session/load`, `session/resume`, `session/fork`를 호출할 때 `cwd`와 함께 `additionalDirectories`로 추가 디렉터리 전체 목록을 보냅니다. 생략하면 `cwd`만 사용합니다. 텍스트 지침은 `systemPrompt`에 `mode: "append"`를 지정하여 추가합니다. 다시 연결할 때 연결별 디렉터리, 지침, MCP 서버를 다시 보내세요. 프롬프트는 이미지, 오디오, 포함된 리소스, 리소스 링크를 지원합니다. Harness UI는 링크의 내용을 가져오지 않습니다.

`session/status`는 `open` 또는 `saved`를 반환합니다. `session/load`는 텍스트와 도구 호출을 재생하며 `session/resume`은 재생을 건너뜁니다. `session/fork`는 같은 `cwd`에 독립 사본을 엽니다. `session/set_title`로 제목을 변경합니다. `session/close`는 진행 중인 턴을 중지하고 Thread를 유지합니다. `session/archive`는 기본 목록에서도 숨깁니다. `session/list`에 `archived: "only"`를 지정해 찾은 다음 `session/unarchive`로 복원합니다. `session/delete`는 Thread를 영구 삭제합니다.

무인 모드에서는 입력이 필요하거나 유효 권한이 `ask` 또는 `deny`인 도구를 숨기며, 외부 ACP 에이전트의 권한 및 입력 요청도 거부합니다. 비대화형 MCP 도구와 셸에는 기존 권한이 적용되며, 사람의 승인이 필요한 셸 호출은 실패합니다. 저장된 미결 결정은 대화형 ACP 세션, TUI 또는 WebUI에서 처리할 수 있습니다. 무인 프롬프트를 한 번만 실행하려면 [`a13n-harness-ui run`](command-reference.md#run)을 사용하세요.

## a13n 프로필 사용

표준 ACP 클라이언트는 도구 진행 상황, 로컬 워크스페이스에 대응하는 파일 diff, 세션 제목, 사용 가능한 명령, 관측한 사용량을 표시할 수 있습니다. ACP 알림, 컨텍스트 압축, 서브에이전트를 지원하는 클라이언트는 `initialize`에서 해당 기능을 요청할 수 있습니다.

### 현재 세션 확인

대화형 ACP 세션에서 `/status`, `/context`, `/usage`, `/tools`, `/work`, `/subagents`, `/executions`, `/config`를 입력합니다. 모델을 호출하거나 대화 기록에 메시지를 추가하지 않고 현재 스레드를 읽습니다. `/usage root`는 집계를 루트 에이전트로 제한하고 `/usage subagents`는 하위 실행의 사용량을 표시합니다. 무인 세션에서는 슬래시 명령을 명시적으로 활성화해야 합니다.

코드로 검사하려면 수락된 `sessionId`로 `_a13n/inspect`를 호출합니다. 예를 들어 `sections: ["context", "usage", "inventory"]`로 현재 컨텍스트 점유량, 관측한 스레드 누적 사용량, 인벤토리를 가져옵니다. 같은 요청에서 `transcript`, `savedOutput`, `childOutput`도 읽을 수 있습니다. 서버가 반환하는 커서와 저장 출력 대상을 사용합니다. 프롬프트가 실행 중일 때도 스레드를 검사할 수 있습니다.

### 구조화된 업데이트 협상

`initialize` 응답은 `dev.a13n.harness-ui`(`version: 2`)와 지원 기능을 알립니다. 표준 ACP의 `protocolVersion: 1`은 그대로 유지됩니다. 프로필을 지원하는 클라이언트는 `initialize`에 다음 `clientCapabilities`를 보낼 수 있습니다.

```json
{
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "events": true,
      "contextBreakdown": true,
      "slashCommands": true
    }
  }
}
```

요청에서 `version`은 선택 사항이며 지정할 경우 `2`여야 합니다. `events`는 `_a13n/event`, 상세 사용량 보고, 출처 인용 패치를 활성화합니다. 인용 패치는 주석을 달 대상 텍스트의 네이티브 `messageId`를 담은 빈 `agent_message_chunk`입니다. `contextBreakdown`은 선택 사항인 문자 수 분류를 추가합니다. `slashCommands`는 무인 세션의 로컬 명령을 활성화합니다. 이 옵션이 없어도 표준 ACP 업데이트와 `_a13n/inspect` 읽기를 사용할 수 있습니다.

`usage_update`로 현재 컨텍스트 창과 확인된 USD 누적 비용을 표시합니다. 프롬프트 결과의 `usage`는 현재 턴을 측정합니다. 프로필 메타데이터의 스레드 집계는 루트 및 하위 실행의 사용량을 구분하고 비용을 알 수 없는 모델을 표시합니다. 사용량 보고 청크는 변경분을 설명하므로 전체 집계를 표시할 때는 보고된 스레드 총계를 사용합니다.

입력을 식별하면서 실행 방향을 조정하려면 프롬프트 `_meta`의 프로필 네임스페이스에 새 `turnId`와 블록별 `inputIds`를 지정합니다. `_a13n/input_accepted`는 입력이 기본 요청에 반영됐음을 확인합니다. `_a13n/steer`에 `sessionId`, `turnId`, `inputId`, `text`를 전달해 열린 턴을 지정합니다. 연결이 끊겼거나 `delivery: "unknown"`을 받으면 방향 조정 입력을 다시 보내지 않습니다. 성공 시 최종 메시지를 확인할 수 있으면 프롬프트 결과의 프로필 메타데이터에 `finalMessage`로 확정된 답변을 표시합니다.

### 세션 범위의 MCP 서버 전달

세션을 열 때마다 신뢰할 수 있는 stdio, Streamable HTTP 또는 SSE 서버를 `mcpServers`에 지정합니다. 원격 서버에는 HTTPS를 사용하세요. 루프백 주소는 인증 헤더가 있는 HTTP도 지원합니다. 서버는 Run 중 필요할 때 시작합니다.

**`--unattended`에서 `unattendedSafeMcpServers`를 생략하면 전달한 모든 서버의 시작이 허용됩니다.** 모두 차단하려면 `[]`를 보내세요. 범위를 제한하려면 아래 예시처럼 허용할 이름만 나열하세요. 도구 권한은 그대로 적용되며 사용자 입력 요청은 비활성화됩니다. 제외한 서버는 `omittedMcpServers`에서 확인합니다.

```json
{
  "cwd": "/absolute/path/to/workspace",
  "mcpServers": [
    { "name": "repo-tools", "command": "/absolute/path/to/mcp-server", "args": [], "env": [] }
  ],
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "unattendedSafeMcpServers": ["repo-tools"]
    }
  }
}
```

`_meta["dev.a13n.harness-ui"].omittedMcpServers`: `[{"name": "...", "reason": "unattended_safety_not_declared"}]`

프로젝트, 스레드, 수신함은 별도의 [WebUI 관리 MCP 엔드포인트](http-api.md#manage-projects-threads-and-inbox-over-mcp)로 관리합니다.

> [!WARNING]
> ACP 프로세스는 Harness UI에 설정된 실행 환경에서 동작합니다. 편집기의 샌드박스 규칙은 적용되지 않습니다. stdio MCP 명령은 ACP 호스트에서 직접 실행되므로 신뢰하는 명령만 전달합니다.
