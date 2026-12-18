---
title: 자주 쓰는 설정 예제
sidebarTitle: 설정 예제
description: 기본 에이전트, 추론 및 컨텍스트 예산, 사용자 지정 게이트웨이, 서브에이전트, 셸 검토, MCP, 스킬을 위한 Harness UI YAML 예제입니다.
---

`a13n-harness-ui config path`로 설정 루트(기본값 `~/.a13n-harness-ui/a13n-harness-ui.yaml`)를 찾고, 해당 디렉터리를 기준으로 아래 예제를 적용한 뒤 `a13n-harness-ui config validate`로 검증합니다.

## 기본 에이전트, 모델, 컨텍스트 예산 변경

`a13n-harness-ui.yaml`에서 새 대화에 쓸 기본 에이전트(`defaults: {agent: agent-coder}`)를 지정합니다. API 키를 저장하고(`a13n-harness-ui auth key set key-primary`) `models/` 아래에 모델 파일을 만듭니다.

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  credential_ref: key-primary # or env: OPENAI_API_KEY
settings:
  thinking: high
model_characteristics:
  context_window_tokens: 128000
  proactive_context_management_threshold: 0.65
  compact_threshold: 0.90
```

에이전트 YAML(`agents/coder.yaml`)에 `model: model-primary`를 지정합니다. 프로젝트에 이전에 선택한 다른 모델이 저장되어 있다면 TUI에서 `/model default`를 실행합니다.

## OpenAI 호환 게이트웨이 연결

`openai-chat:`을 사용하거나 게이트웨이에서 지원하는 경우 `openai-responses:`를 사용합니다. 엔드포인트 URL은 `model_configuration.base_url`에 둡니다.

```yaml title="models/compatible.yaml"
schema_version: "1"
kind: model
id: model-compatible
name: Compatible API
route: openai-chat:your-model-id
authentication:
  kind: api_key
  credential_ref: key-compatible
model_configuration:
  base_url: https://api.example.com/v1
settings: {}
```

## 셸 검토 설정

루트 및 하위 실행의 `environment.shell_exec` 호출이 실행되기 전에 검토 모델 또는 TypeSafe Jev가 점수를 매기도록 설정합니다. [셸 검토 단축 설정](configuration.md#shell-review-shortcut)을 참고합니다.

```yaml title="a13n-harness-ui.yaml — merge into security"
security:
  shell_review:
    enable: true
    risk_threshold: extra_high
    model: model-review
    on_flagged: approval_required
    on_error: allow
```

TypeSafe Jev를 `model-review`로 사용하려면 모델에 `route: typesafe:jev-latest`와 `authentication: {kind: api_key, env: TYPESAFE_API_KEY}`를 지정해 저장합니다.

## MCP 도구 주석으로 승인 요청하기

MCP 서버가 파괴적 작업으로 표시한 도구를 사용하기 전에 승인받도록 에이전트에 권한 기능을 추가합니다. 에이전트에 이미 `ToolPermissionsCapability`가 있다면 해당 항목에 설정을 합칩니다.

```yaml
capabilities:
  - capability: ToolPermissionsCapability
    configuration:
      respect_mcp_annotations: true
```

기본값은 `false`입니다. 활성화하면 상속 권한이 `readOnlyHint: true`로 표시된 도구는 허용하고, `destructiveHint: true`로 표시된 도구에는 승인을 요청합니다. 읽기 전용으로도 표시된 도구는 승인 요청에서 제외됩니다. 다른 도구는 원래 기본값을 유지합니다. 서버 주석은 힌트입니다. 권한 정책을 강제하려면 명시적인 규칙을 사용합니다.

## 내장 서브에이전트, MCP 서버, 스킬 활성화

- **내장 서브에이전트(`explorer`, `code-reviewer`, `executor`):** `a13n-harness-ui.yaml`에 `subagents: {include: [explorer, code-reviewer]}`를 합칩니다. `[]`를 지정하면 자동 포함을 끌 수 있습니다. `a13n-harness-ui config subagents --format json`으로 확인합니다.
- **에이전트의 MCP 서버와 스킬:** `mcp/docs.yaml`을 등록하고([MCP 가이드](mcp.md)), 에이전트 YAML에 `mcp_servers`와 `skills`를 합칩니다. `SKILL.md`는 `.agents/skills/<name>/` 아래에 둡니다. [스킬](skills-and-content-plugins.md)을 참고합니다.

```yaml title="agents/coder.yaml — merge into existing Agent"
mcp_servers: [mcp-docs]
capabilities:
  - capability: dynamic_environment
    configuration: {files_enabled: true, shell_enabled: true}
  - capability: skills
    configuration: {}
```

## 표시, 도구 시간 제한, 다중 루트 프로젝트 조정

```yaml title="a13n-harness-ui.yaml — merge into display and tools"
display:
  theme: dark
  mode: detailed
  show_status: true
  max_tool_result_lines: 15
  max_tool_argument_chars: 8192
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  interaction_timeout_seconds: 300
  enable_codeact: true
```

여러 저장소가 있는 워크스페이스는 `projects/*.yaml`에 루트를 순서대로 지정합니다. [프로젝트](environments-and-projects.md#project-file-reference)를 참고합니다. 변경이 반영되지 않으면 `config path`와 `config validate`를 실행하고 `/status`에서 재정의된 값을 확인한 뒤 새 실행을 시작합니다. 무효한 변경은 기존에 수락한 설정을 유지하므로 데이터 디렉터리를 지우지 않습니다.
