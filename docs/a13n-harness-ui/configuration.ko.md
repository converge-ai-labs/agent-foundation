---
title: 설정 참조
description: Harness UI 루트 a13n-harness-ui.yaml 파일, 리소스 디렉터리, 우선순위, 내장 도구, 메모리, WebUI 서버 설정을 설명합니다.
---

Harness UI는 루트 파일(`a13n-harness-ui.yaml`) 하나와 같은 위치의 리소스 디렉터리(`models/`, `agents/`, `projects/`, `devices/`, `mcp_servers/`, `subagents/`, `web_providers/`)를 읽습니다.

## 설정 파일 찾기 및 검증

```console
a13n-harness-ui config path
a13n-harness-ui config validate
```

기본 루트 경로는 `~/.a13n-harness-ui/a13n-harness-ui.yaml`입니다. 다른 설정 트리를 사용하려면 하위 명령 앞에 `--config /path/to/a13n-harness-ui.yaml`을 지정합니다.

`config path`는 YAML을 읽지 않고 경로만 확인합니다. `config validate`는 지정한 설정 파일과 설치된 확장 기능을 검사합니다. 두 명령 모두 App을 시작하거나 로그인 정보를 가져오거나 데이터 디렉터리를 변경하지 않습니다. `config show`와 `config subagents`는 App을 시작하고 승인된 설정을 읽습니다.

| 리소스 디렉터리 또는 파일    | 포함 내용                                                                                   |
| ---------------------------- | ------------------------------------------------------------------------------------------- |
| `models/*.yaml`              | [제공업체 연결, 자격 증명, 요청 설정](models-and-authentication.md#model-file-reference)    |
| `agents/*.yaml`              | [지침, 모델 선택, 기능, 하위 에이전트](agents-and-subagents.md#agent-file-reference)        |
| `web_providers/*.yaml`       | [재사용 가능한 호스트 검색 및 스크래핑 계정](native-and-web-tools.md#web-provider-accounts) |
| `subscription_groups/*.yaml` | [순서가 있는 구독 계정 그룹](models-and-authentication.md#account-store-locations)          |
| `projects/*.yaml`            | [작업 루트, Device 바인딩, 기본값](environments-and-projects.md#project-file-reference)     |
| `devices/*.yaml`             | [원격 Envd 기기 연결](environments-and-projects.md#add-device-bindings)                     |
| `mcp/*.yaml`                 | [MCP 서버 정의](mcp.md#mcp-field-reference)                                                 |
| `subagents/*.md`             | [간단한 Markdown 서브에이전트](agents-and-subagents.md#write-a-markdown-subagent)           |
| `AGENTS.md`                  | [전역 에이전트 지침](agents-and-subagents.md#instructions-and-guidance)                     |

## 설정 우선순위와 적용 시점

새 대화의 기본값은 **명시적인 CLI 또는 UI 선택 → 프로젝트 기본값 → 에이전트 기본값 → 루트 `defaults`** 순서로 결정합니다. 진행 중인 실행은 캡처한 설정을 유지하며 편집 내용은 이후 실행부터 적용합니다.

Harness UI의 기본값은 `run_configuration.private_network_access: allow_local`입니다. 따라서 네이티브 채팅은 로컬 모델과 도구에 연결할 수 있습니다. 직접 연결을 공개 주소로 제한하려면 루트 값을 `deny`로 설정하세요. Agent YAML 리소스의 최상위에 `private_network_access`를 지정할 수 있습니다. Thread 구성의 같은 필드가 Agent보다 우선하며 `null`로 설정하면 상위 값을 상속합니다. 변경 사항은 이후 Run에 적용됩니다.

## 최소 루트 설정 파일

```yaml title="a13n-harness-ui.yaml"
schema_version: "1"
defaults:
  agent: agent-coder
  environment_profile: environment-native
```

## 내장 도구와 서브에이전트

```yaml title="a13n-harness-ui.yaml — tools, input, and subagents"
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  enable_codeact: true
  execution:
    mode: auto
    foreground_wait_seconds: 5
  interaction_timeout_seconds: 120
input:
  steering_mode: immediate # or queued
agent_creation:
  allowed_agents: null # omit/null for all agents, [] to disable, or list IDs
  default_agent: null
  allowed_models: [model-primary]
  default_model: model-primary
subagents:
  include: [explorer, code-reviewer, executor]
  max_concurrent: 8
  dynamic:
    enabled: true
```

- `tools.enable_ask_user_question` / `enable_codeact`: 에이전트에서 자동으로 선택하거나 명시적으로 설정한 경우 모두에 적용되는 전역 스위치입니다.
- `tools.ask_user_question_mode`: 기본값 `async`에서는 [WebUI](webui.md#pending-questions-approvals-and-external-results)나 [터미널](everyday-use.md#approvals-and-questions)에서 답하는 동안 대화형 에이전트가 계속 작업합니다. 질문이 실행을 멈추게 하려면 `sync`를 선택합니다. WebUI에서는 **Settings → Chats**에서 모드를 바꿉니다.
- `tools.execution`: 기본값인 `mode: auto`는 CodeAct 및 하위 MCP 호출과 같이 지원되는 호스트 도구를 5초 후 백그라운드로 넘깁니다. 네이티브 에이전트와 ACP 에이전트에 모두 적용됩니다. `mode: inline`은 계속 대기하지만, 프로세스 기반 Shell은 `foreground_wait_seconds`가 지나면 여전히 백그라운드로 전환됩니다.
- `input.steering_mode`: 기본값 `immediate`는 모델 생성을 중단하거나 지원하는 도구 대기를 해제합니다. `queued`는 다음 안전한 경계에서 방향 조정 입력을 전달합니다.
- `agent_creation`: 에이전트가 생성 요청을 할 때 허용되는 에이전트와 모델 및 기본값을 지정합니다. 기존 키 `subagents.dynamic.{allowed_models, default_model}`는 로드할 때 충돌을 확인한 뒤 `agent_creation`으로 옮기며, WebUI에서 저장하면 자동 마이그레이션합니다.

모델, 네이티브 에이전트, ACP 에이전트 YAML은 모두 선택적 `description`(최대 2048자)을 사용할 수 있습니다. 리소스가 어떤 작업에 적합한지 설명하고 실행 지침은 에이전트의 `instructions` 필드에 둡니다.

## 셸 검토 단축 설정

루트 실행과 하위 실행의 `environment.shell_exec` 호출에 LLM 자동 검토를 적용합니다.

```yaml title="a13n-harness-ui.yaml — security.shell_review"
security:
  shell_review:
    enable: true
    model: model-reviewer
    risk_threshold: extra_high
    on_flagged: approval_required
    on_error: allow
```

승인 임곗값과 Codex Guardian 연동은 [셸 검토 설정](configuration-recipes.md#configure-shell-review)을 참고합니다.

## 컨텍스트 복구

자동 컨텍스트 복구는 기본으로 켜져 있습니다. 사전 압축 여부와 상관없이 제공업체의 컨텍스트 창이 넘쳤을 때 복구합니다.

## 표시 설정

인스턴스의 표시 옵션과 알림 소리는 `a13n-harness-ui.yaml` 또는 **Settings → General**에서 설정합니다.

인스턴스 전체의 수신함 옵션(`inbox.enabled`, `inbox.auto_mark_read`, 둘 다 기본값 `true`)은 `a13n-harness-ui.yaml` 또는 **Settings → Chats → Inbox**에서 정합니다. 각 옵션의 동작은 [수신함 보기](webui.md#read-your-inbox)를 확인합니다.

## 후속 메시지 제안

**Settings → Chats → Context & follow-ups**를 열고 **Suggest follow-ups**를 켭니다. 답변이 끝나면 빈 입력창에 후속 메시지 제안이 표시될 수 있습니다. Tab으로 삽입하거나 Escape로 닫습니다. 전송 여부는 사용자가 결정합니다.

네이티브 대화는 마지막 답변의 모델과 컨텍스트를 사용합니다. ACP 대화에서는 **ACP follow-up model**을 선택합니다. Harness UI는 대화의 짧은 발췌문, 스레드와 작업 요약, 활성화된 메모리에서 고른 발췌문을 모델에 보냅니다. 사용자가 입력한 텍스트가 없으면 언어 선택에 참고할 수 있도록 전역 지침의 짧은 발췌문도 보냅니다. 워커 대화에서도 제안을 받으려면 **Suggest follow-ups in Coordinator workers**를 켭니다. 이 설정은 `a13n-harness-ui.yaml`의 `input_prediction.enabled`, `input_prediction.model`, `input_prediction.include_workers`에 해당합니다.

## 대화 제목

**Settings → Chats → Chat titles**에서 제목용 모델을 선택하거나 “영어로 다섯 단어 미만의 제목을 작성하세요”처럼 지침을 지정합니다. 같은 지침(`a13n-harness-ui.yaml`의 `chat_title_instructions`)이 새 대화와 **Rename chat → Generate title**에 적용됩니다. 자동 제목을 꺼도 **Generate title**을 사용할 수 있습니다.

제목 요청은 참조를 위해 전역 `AGENTS.md`에서 최대 4,000자를 제목 모델에 보냅니다. 사용자 지정 지침이 없다면 제목은 메시지의 언어를 따릅니다. 이미지만 보낸 경우처럼 언어가 확실하지 않을 때는 전역 커뮤니케이션 언어 설정을 사용합니다.

채팅 제목의 URL 힌트는 Run이 사설 네트워크 접근을 허용해도 공개 대상만 사용하며 Run의 호스트 규칙을 따릅니다.

## 채팅 보존 기간

Harness UI는 보존 정책 적용 대상 채팅을 30일 동안 사용하지 않으면 보관하고, 보관 후 7일이 지나면 영구 삭제합니다. **Settings → Chats → Chat retention** 또는 루트 YAML의 `thread_retention.archive_after_days`와 `thread_retention.delete_after_archive_days`에서 기간을 변경할 수 있습니다. 각 항목에는 양의 정수 일수 또는 `never`를 지정합니다. 저장된 정책은 다음 유지 관리부터 적용됩니다.

고정하거나 별표를 붙인 채팅, 아직 처리하지 않은 **Needs you** 항목, 활성 직접 공유, 보내지 않은 초안, 일정에 연결된 채팅과 진행 중인 작업은 보호됩니다. **Archived chats**에서 삭제까지 남은 기간을 확인할 수 있습니다. 채팅을 복원하면 미사용 기간을 다시 계산합니다.

## 파일 메모리

`memory/` 아래에 영속적인 전역 및 프로젝트 Markdown 메모리를 활성화합니다.

```yaml title="a13n-harness-ui.yaml — memory"
memory:
  enabled: true
  auto_organize:
    enabled: true
    model: model-primary
```

WebUI의 **Memory** 패널에서 메모리 파일과 정리 기록을 확인할 수 있습니다.

## 미디어 이해와 음성 입력

- `media_understanding`(`image`, `audio`, `video`): 현재 모델이 해당 미디어를 직접 읽을 수 없을 때 사용하는 저장된 대체 모델 ID입니다. [미디어 이해 기본값](models-and-authentication.md#media-understanding-defaults)을 참고합니다.
- `dictation`: **Settings → Chats → Dictation**에서 Codex 구독 또는 오디오 입력 모델을 받아쓰기에 사용하도록 설정합니다. [음성 입력](webui.md#voice-input)을 참고합니다.

## 로컬 Envd 런타임

`a13n-harness-ui.yaml`의 `envd:`에서 관리형 또는 사용자 지정 `a13n-envd` 실행 파일, 로컬 Computer Use(`computer_use: true`), 리소스 모니터링 간격(`monitoring_interval_seconds: 60`, 범위 10~60)을 설정합니다. [로컬 Envd 관리](environments-and-projects.md#manage-local-envd)를 참고합니다.

## 호스트 브라우저

Chromium 실행 파일이나 샌드박스 플래그를 바꾸려면 `a13n-harness-ui.yaml`의 `browser:`를 설정합니다. [호스트 브라우저](host-browser.md)를 참고합니다.

## WebUI 허용 출처

리버스 프록시 뒤에서 WebUI를 운영할 때 허용할 `Host` 및 `Origin` 주소를 제한합니다.

```yaml title="a13n-harness-ui.yaml — webui.allowed_origins"
webui:
  allowed_origins:
    - https://workbench.example.com
```

기본값 `[]`은 리스너 주소만 허용하고 `["*"]`는 모든 출처를 허용합니다. [리버스 프록시](running-webui.md#reverse-proxies-and-public-addresses)를 참고합니다.

## WebUI Bot

선택 기능인 상시 실행 Bot은 `a13n-harness-ui.yaml`의 `webui.bot:`에서 설정합니다. [Bot](bot.md)을 참고합니다.

## MCP 호스트 소유권

- `mcp.host_owned_servers`: 실행 간에 클라이언트를 유지할 MCP 서버 ID 목록입니다.
- `mcp.protocol_overrides`: 서버 ID를 `auto`, `legacy`, `2026-07-28` 중 하나에 매핑합니다.

## 객체 저장소

Harness UI는 스레드 범위의 로컬 객체 저장소를 자동으로 유지합니다. 임베딩 시 `HarnessUiSettings`의 `ObjectStoreSettings`에 해당합니다. 모델 기록에 Base64 페이로드를 반복해 넣지 않고 `object_ref_tools`로 미디어와 큰 출력물을 여러 도구 호출에 재사용할 수 있습니다.

## 하위 에이전트 세부 정보 보존 기간

Harness UI는 실행을 마친 하위 에이전트의 상세 기록과 재개용 체크포인트를 기본적으로 7일 동안 보존합니다. 기간이 지나도 실행 상태, 실패 정보, 저장된 최종 답변은 확인할 수 있습니다. 작업을 이어가려면 저장된 답변을 컨텍스트로 제공하여 새 하위 에이전트에 위임하세요.

루트 YAML 파일에서 양의 정수로 일수를 지정하거나 `"never"`로 만료를 비활성화하세요. 변경 사항을 적용하려면 Harness UI를 다시 시작하세요.

```yaml
process:
  subagent_detail_retention_days: "never"
```
