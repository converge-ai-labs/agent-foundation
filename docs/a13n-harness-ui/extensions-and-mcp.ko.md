---
title: 도구와 확장 유형
description: 스킬, 콘텐츠 플러그인, MCP 서버, 커넥터, Python Harness 플러그인을 비교해 작업 환경에 맞는 확장 방식을 선택합니다.
---

에이전트에 새 도구를 추가하려면 먼저 어떤 구성 요소가 제공하는지 확인합니다. 대부분의 내장 기능은 에이전트 YAML에서 선택하는 \*\*기능(Capability)\*\*입니다. 외부 서버는 **MCP**를 사용합니다. 파일과 셸 작업을 실행할 위치는 실행 환경이 결정합니다.

| 하려는 일                                | 설정할 항목                      | 가이드                                                   |
| ---------------------------------------- | -------------------------------- | -------------------------------------------------------- |
| 파일 읽기 또는 명령 실행                 | 에이전트의 `dynamic_environment` | [파일과 셸](#files-and-shell)                            |
| 모델 제공업체에서 검색하거나 이미지 생성 | 네이티브 도구 기능               | [네이티브 도구](native-and-web-tools.md)                 |
| 외부 도구 서버 연결                      | MCP 리소스 및 선택               | [MCP 설정](mcp.md)                                       |
| 재사용 가능한 지침 추가                  | 스킬 또는 Markdown 서브에이전트  | [스킬과 콘텐츠 플러그인](skills-and-content-plugins.md)  |
| 실행할 컴퓨터나 격리 방식 변경           | 실행 환경 프로필                 | [실행 환경](environments-and-projects.md)                |
| 설치된 Python 미들웨어 추가              | Harness 플러그인 리소스          | [플러그인 파일](#harness-plugin-and-run-extension-files) |

인스턴스 전체에서 공유하는 WebUI 계정에는 [커넥터](connectors.md)를 사용합니다. GitHub 같은 구체적인 서비스 통합은 비공개 계정 설정을 사용하며 새 WebUI 루트 실행에 자동으로 포함됩니다. 커넥터 SDK의 Remote MCP 지원은 개발자 라이브러리입니다. 임의의 MCP 서버는 별도의 MCP 설정에 등록합니다. 파일에 정의한 MCP 서버는 터미널에서도 에이전트 리소스로 명시적으로 선택합니다.

## 에이전트 기능

기존 [에이전트](agents-and-subagents.md#create-an-agent-from-files)를 사용합니다. `a13n-harness-ui config path`로 설정 트리를 찾습니다. `configuration_path`로 표시된 루트 YAML 옆 `agents/`에서 해당 파일을 편집합니다.

1. 에이전트의 `capabilities` 목록에 필요한 항목을 추가합니다. 다른 항목은 그대로 두고 같은 기능이 이미 있으면 그 항목을 수정합니다.
2. 해당 기능의 `configuration` 매핑에 설정을 넣습니다.
3. `a13n-harness-ui config validate`를 실행합니다. `valid`와 `capability_warnings`를 함께 확인합니다. 사용할 수 없거나 설정이 유효하지 않은 일반 기능은 건너뛰어 나머지 설정을 사용할 수 있습니다.
4. 해당 에이전트로 새 대화를 시작하고 기능을 사용하도록 요청합니다. 검증 후 도구를 호출하는 테스트 프롬프트를 보내 실제 도구 결과에서 연결과 모델 지원 여부를 확인합니다.

설정 스키마는 설치된 기능이 정의합니다. YAML은 카탈로그 키로 구현을 선택하며 Python 코드를 설치하거나 임의의 모듈을 가져오지 않습니다. 권한과 검토 기능은 일반 선택기에서 제외됩니다. 셸 검토에는 아래의 루트 단축 설정을 사용합니다. 이전에 명시적으로 작성한 권한 정책도 계속 지원합니다.

### 파일과 셸

다음 설정을 에이전트 파일에 합칩니다.

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
```

필요한 파일 또는 셸 작업을 지원하는 [실행 환경](environments-and-projects.md)을 선택합니다. 변경을 요청하기 전에 에이전트에 작업 디렉터리 목록을 보여 달라고 요청합니다. 도구에는 해당 기능과 작업을 지원하는 실행 환경이 모두 필요합니다. 루트 도구 스위치는 인스턴스 전체에서 도구를 끌 수 있습니다.

에이전트의 `tools` 목록으로 노출할 도구를 정확한 이름에 따라 추가로 제한할 수 있습니다. `glob`, `grep`, `ls`, `view`만 노출하려면 [읽기 전용 도우미 예제](agents-and-subagents.md#write-a-markdown-subagent)를 참고합니다.

### 셸 검토

셸 요청을 검토하려면 아래 설정을 **루트** `a13n-harness-ui.yaml`에 합칩니다. `model-review`는 기존 모델의 ID여야 합니다.

```yaml title="a13n-harness-ui.yaml — merge fragment"
security:
  shell_review:
    enable: true
    model: model-review
    risk_threshold: high
```

설정을 검증한 뒤 새 실행에서 정책을 테스트합니다. 루트 검토 필드는 대응하는 셸 검토 설정만 재정의하고 그 외의 에이전트 규칙은 유지합니다. `enable: false`는 에이전트에서 명시적으로 작성한 정책을 바꾸지 않습니다. 검토 단계는 요청을 평가하고 실행 환경은 격리를 담당합니다. 승인 동작, 오류 정책, Guardian 연동은 [셸 검토 예제](configuration-recipes.md#configure-shell-review)를 참고합니다.

### 컨텍스트 관리

에이전트가 컨텍스트를 모니터링하고 인계용 요약을 작성하며 긴 기록을 압축하도록 다음 항목을 추가합니다.

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: runtime_context
    configuration: {}
  - capability: handoff
    configuration: {}
  - capability: compaction
    configuration: {}
```

컨텍스트 예산은 모델의 `model_characteristics`에서 한 번 지정합니다. [모델 예산](models-and-authentication.md)을 참고합니다. 에이전트에 알려 주는 예산을 재정의하려면 `runtime_context.configuration.context_window_tokens`를, 기록을 압축할 시점을 재정의하려면 `compaction.configuration.trigger_tokens`를 설정합니다.

인계에는 `handoff.configuration`에 두 가지 알림 설정이 있습니다. `summary_reminder_tokens`는 도구 결과 뒤 알림을 표시할 토큰 수입니다. `0`은 모든 배치마다 알리고, `null`은 알림을 끕니다. `new_task_summary_reminder_threshold`는 [새 작업에 적용되는 인스턴스 임곗값](webui.md#organize-projects-and-work-in-a-conversation)을 `0.75` 같은 비율로 재정의하며, `null`은 해당 에이전트의 새 작업 알림을 끕니다. 두 알림을 모두 끄면서 `summarize` 도구를 계속 사용하려면 `include_summary_reminder: false`로 설정합니다.

### 반복 동작 감지

반복 감지를 사용하려면 에이전트 파일에 네이티브 기능을 추가합니다.

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: DetectLoops
    configuration:
      action: nudge
```

`nudge`는 호출 반복, 동일 결과, 번갈아 반복하는 호출, 반복 텍스트가 감지되면 모델에 접근 방식을 바꾸도록 요청합니다. 감지 시 실행을 실패 처리하려면 `action: error`를 사용합니다. 의도적으로 폴링할 경우에는 임곗값이나 관측 구간을 늘리거나 `repeated_call_threshold: null`과 `repeated_result_threshold: null`을 지정합니다. 모델 수준의 호출을 관찰하므로 CodeAct의 내부 호스트 호출은 대상이 아닙니다. 이어서 실행하거나 복구하는 경우를 포함해 네이티브 모델 호출 시도마다 횟수를 새로 셉니다. 강제 예산에는 사용량 제한을 유지합니다. 기본값과 Python 조합 방법은 [Harness 반복 감지](../a13n-harness/capabilities.md#detect-repeated-action-loops)를 확인합니다.

### 작업, 질문, CodeAct

Harness UI는 기본으로 `file_context`와 `working_state`를 추가합니다. 루트 스위치가 켜져 있으면 `user_interaction`과 `codeact`도 추가합니다. 스킬, Web 액세스, 인계, 사전 컨텍스트 압축은 에이전트에서 선택해야 합니다. [컨텍스트 복구](configuration.md#context-recovery)는 사전 압축과 관계없이 기본으로 켜져 있습니다.

| 기능          | 설정                                                                                      | 확인 방법                                                                             |
| ------------- | ----------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| 작업 및 메모  | 기본값 `working_state`. `configuration: {notes_enabled: false}`를 명시하면 메모를 끕니다. | 작업 목록을 요청합니다. F2는 저장된 작업 정보를 표시합니다.                           |
| 구조화된 질문 | 루트 `tools.enable_ask_user_question`                                                     | 질문 시 사용자 답변을 기다리도록 실행을 일시 중지할 수 있습니다.                      |
| CodeAct       | 루트 `tools.enable_codeact`                                                               | 에이전트가 `run_code` 또는 `run_program`으로 지원되는 도구 호출을 조합할 수 있습니다. |

질문 및 CodeAct 스위치는 에이전트에서 명시적으로 선택한 경우에도 적용됩니다. CodeAct는 제한된 Python을 실행하고 외부 효과에는 기존 권한을 적용한 도구를 사용합니다. `store`, `load`, `forget`은 명시적인 JSON 상태를 관리하고, 저장한 키 이름은 컨텍스트에 표시합니다. 상태 한도를 바꾸려면 `codeact` 기능의 `max_state_bytes`와 `max_state_entries`를 설정합니다. [루트 도구 설정](configuration.md#built-in-tools-and-subagents)과 [질문 처리](everyday-use.md#approvals-and-questions)를 참고합니다.

## 네이티브 검색과 이미지 생성

모델 제공업체가 도구를 제공한다면 [네이티브 검색 및 이미지 생성 예제](native-and-web-tools.md#native-search-and-image-generation)를 사용합니다. 에이전트에서 선택하는 이 기능은 호스트 측 Web 검색 및 스크래핑 제공업체와 별개입니다.

## MCP 서버

[MCP 설정](mcp.md)에 따라 서버 리소스를 만들고 ID를 선택한 뒤 도구 호출 하나를 테스트합니다. 파일 생성과 서버 선택은 별도 단계입니다.

### MCP 필드 참조

명령, HTTP, 인증, 연결 수명 주기 설정은 [MCP 필드 참조](mcp.md#mcp-field-reference)를 확인합니다.

## 스킬

재사용할 절차나 참조 자료를 추가하려면 [스킬과 콘텐츠 플러그인](skills-and-content-plugins.md)을 참고합니다. `skills` 기능을 선택하고 실행 환경에서 원본을 읽을 수 있도록 합니다. 스킬 검색을 통해 에이전트는 참고 자료를 찾으며, 작업에는 설정된 도구와 권한을 그대로 사용합니다.

## 콘텐츠 플러그인

콘텐츠 플러그인은 편집 가능한 스킬과 Markdown 서브에이전트를 묶어 배포합니다. [번들을 설치](skills-and-content-plugins.md#install-a-content-plugin)하고 필요한 콘텐츠를 선택해 새 실행에서 테스트합니다. [제거](skills-and-content-plugins.md#remove-a-content-plugin)하면 설치 디렉터리와 로컬 변경까지 삭제됩니다. 자체 번들을 배포하려면 [저장소 형식](skills-and-content-plugins.md#author-a-content-plugin-repository)을 따릅니다.

## Harness 플러그인과 Run Extension 파일

이 리소스는 설치된 Python 통합을 선택합니다. 파일을 작성하기 전에 Harness UI와 같은 Python 환경에 통합을 설치하고, 통합 문서에서 팩터리 키와 설정 스키마를 확인합니다.

1. 선택한 루트 YAML 옆 `extensions/` 아래에 리소스 파일을 만듭니다.
2. 해당 에이전트, 프로젝트, 루트 기본값 중 적절한 곳에서 리소스 ID를 선택합니다.
3. `a13n-harness-ui config validate`를 실행합니다. 팩터리가 누락되었거나 설정이 잘못되었다면 수정합니다.
4. 해당 선택으로 새 스레드를 시작하고 통합 문서에 나오는 동작을 테스트합니다.

다음 템플릿의 `vendor.memory`와 `configuration`을 설치한 통합의 팩터리 키와 설정으로 바꿉니다.

```yaml title="extensions/memory.yaml — template; replace factory key"
schema_version: "1"
kind: harness_plugin
id: plugin-memory
name: Memory integration
plugin_key: vendor.memory
configuration: {}
```

이 리소스를 사용하려면 기존에 선택한 ID를 유지하면서 `harness_plugins: [plugin-memory]`를 에이전트에 합칩니다. 기존 스레드는 저장한 플러그인 선택을 유지합니다. 새 스레드에 적용되는 기본값을 바꿔도 기존 값에는 영향이 없습니다.

| 리소스 `kind`               | ID 접두사      | 필수 구현 키                  | 설정                                                                | 선택 위치                                                            |
| --------------------------- | -------------- | ----------------------------- | ------------------------------------------------------------------- | -------------------------------------------------------------------- |
| `harness_plugin`            | `plugin-`      | `plugin_key`                  | `configuration`, 기본값 `{}`                                        | 에이전트 또는 루트 `defaults.harness_plugins`                        |
| `environment_run_extension` | `extension-`   | `extension_key`               | `configuration`, 기본값 `{}`                                        | 새 스레드의 프로젝트 또는 루트 `defaults.environment_run_extensions` |
| `environment_profile`       | `environment-` | `provider_key`, `adapter_key` | `provider_configuration`, `adapter_configuration`, 각각 기본값 `{}` | 실행 환경 선택                                                       |

세 종류 모두 `schema_version: "1"`, `kind`, `id`, `name`이 필요합니다. 비밀 값은 통합의 자격 증명 참조 필드를 통해 참조해 YAML에 평문 키가 들어가지 않도록 합니다. 제공업체 설정 절차는 [사용자 지정 실행 환경 프로필](environments-and-projects.md#custom-environment-profiles)을 참고합니다.
