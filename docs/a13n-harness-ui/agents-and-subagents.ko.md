---
title: 에이전트와 서브에이전트
description: YAML로 맞춤형 에이전트를 정의하고 Markdown으로 간단한 서브에이전트 역할을 작성합니다. 역할에 맞게 지침과 도구 권한을 설정하고 상위 에이전트의 모델을 상속하거나 전용 모델을 지정하는 방법을 알아봅니다.
---

**에이전트**(`agents/*.yaml`)에는 모델과 지침, 사용할 기능을 설정하고 필요에 따라 서브에이전트를 추가합니다. 먼저 루트 에이전트 하나로 시작합니다. 특정 작업을 위임할 때는 내장 서브에이전트를 사용하거나, 작업에 맞는 서브에이전트를 동적으로 생성하거나 직접 정의할 수 있습니다.

## 파일로 에이전트 만들기

`a13n-harness-ui config path`를 실행해 설정 디렉터리의 위치를 확인합니다. 기본 위치는 `~/.a13n-harness-ui/`입니다.

1. **모델을 만듭니다.** [초기 설정](setup.md)에서 만든 모델의 ID를 재사용해도 됩니다.

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  env: OPENAI_API_KEY
```

2. `agents/coder.yaml`에 **루트 에이전트를 정의합니다.**

```yaml title="agents/coder.yaml"
schema_version: "1"
kind: agent
id: agent-coder
name: Coding agent
model: model-primary
instructions: |
  Make focused changes. Read the relevant code first, validate the changed
  behavior, and report the result.
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
subagents: []
```

3. **설정을 검증하고 에이전트를 실행합니다.**

```console
a13n-harness-ui config validate
cd /absolute/path/to/your-repository
a13n-harness-ui --agent agent-coder
```

이 에이전트를 기본으로 사용하려면 `defaults: {agent: agent-coder}`를 `a13n-harness-ui.yaml`에 추가합니다.

## 외부 ACP 에이전트 추가

WebUI 설정 마법사에서 \*\*External CLI agents (ACP)\*\*를 열고 Antigravity, Claude Code, Codex 등의 프리셋 중 하나를 선택합니다. **Settings → Agents**에서 ACP 에이전트를 추가하거나 터미널에서 `a13n-harness-ui setup`을 실행해도 됩니다. `agy acp`를 사용하려면 Harness UI 호스트에 [Antigravity CLI](https://antigravity.google/docs/getting-started?tab=cli)를 설치합니다.

Claude Code와 Codex는 호스트의 `PATH`에 설치된 어댑터를 우선 사용합니다. **Can run with npx**가 표시되면 **Check connection**을 선택해 어댑터를 실행합니다. 처음 연결을 확인할 때는 패키지를 다운로드하느라 몇 분 정도 걸릴 수 있습니다. 두 어댑터 모두 해당 CLI를 포함합니다. Claude Code 어댑터에는 Node.js 22 이상이 필요합니다.

| 프리셋                                                                 | Harness UI 호스트에 어댑터를 설치하는 명령             | ACP 실행 파일      |
| ---------------------------------------------------------------------- | ------------------------------------------------------ | ------------------ |
| [Claude Code](https://github.com/agentclientprotocol/claude-agent-acp) | `npm install -g @agentclientprotocol/claude-agent-acp` | `claude-agent-acp` |
| [Codex](https://github.com/agentclientprotocol/codex-acp)              | `npm install -g @agentclientprotocol/codex-acp`        | `codex-acp`        |

이전에 `@zed-industries` 어댑터를 설치했다면 위 표의 패키지로 교체합니다. 두 어댑터 모두 실행 파일 이름이 이전과 같아서 `PATH`에 구버전이 남아 있으면 `npx`보다 먼저 실행됩니다. 리소스에 이전 패키지를 실행하는 명령을 직접 지정했다면 명령을 수정하거나, 프리셋이 다시 어댑터를 자동으로 찾도록 명령을 지웁니다.

연결을 확인할 때 표시되는 안내에 따라 로그인합니다. 연결 확인이나 로그인이 너무 오래 걸리면 **Cancel**을 선택한 다음 **Check again**을 선택해 CLI의 현재 상태를 확인합니다. 터미널 로그인 명령은 Harness UI 호스트에서 실행하며, Windows에서는 PowerShell을 사용합니다. 터미널 로그인에 추가 환경 변수가 필요하다면 해당 어댑터의 로그인 안내를 따릅니다.

현재 Claude Code 어댑터는 Claude의 프로젝트 지침 설정을 따릅니다. 프로젝트에 `AGENTS.md`와 `CLAUDE.md`가 모두 있다면 `@AGENTS.md`를 `CLAUDE.md`에 추가해 Claude가 두 파일을 함께 사용하도록 할 수 있습니다.

## 외부 ACP 에이전트의 기본값 설정

WebUI의 **Settings → Agents**에서 저장된 ACP 에이전트를 선택하고 **Default options** 아래의 **Load options**를 클릭합니다. 옵션 목록을 불러올 때는 기본 프로젝트의 워크스페이스를 사용합니다. 호스트에서 연결을 확인할 때 로그인을 요청하더라도 워크스페이스에서 자체 인증 정보를 제공할 수 있습니다. 모델을 변경하면 추론 수준 등 해당 모델에 따라 달라지는 옵션이 갱신됩니다. 설정값을 지우려면 **Agent default**를 선택한 다음 변경 사항을 저장합니다.

`default_options`를 직접 수정해도 됩니다. 이 항목은 `acp_agents/` 아래의 리소스에 있습니다. 다음 예시처럼 에이전트가 제공하는 ID와 값을 사용합니다.

```yaml
default_options:
  mode: plan
```

이 기본값은 WebUI와 터미널에서 새 세션을 시작할 때 적용되며, 워커용 세션에도 적용됩니다. 대화별로 선택한 값이 우선하며, 이미 프롬프트를 보낸 대화에서는 저장된 선택을 유지합니다. 에이전트가 더 이상 설정된 기본값을 제공하지 않으면 새 세션에서는 해당 옵션에 외부 에이전트의 현재 값을 사용합니다.

## 내장 서브에이전트

Harness UI는 내장 서브에이전트 세 가지를 제공합니다. **루트 YAML 파일**(`a13n-harness-ui.yaml`)에서 사용할 서브에이전트를 지정합니다.

| 이름            | 역할                                             |
| --------------- | ------------------------------------------------ |
| `explorer`      | 구현 코드를 찾아 관련 파일의 위치를 알려 줍니다. |
| `code-reviewer` | 변경 사항을 검토하고 중요한 결함을 보고합니다.   |
| `executor`      | 범위와 기대 결과가 명확한 작업을 수행합니다.     |

```yaml title="a13n-harness-ui.yaml"
subagents:
  include: [explorer, code-reviewer]
```

내장 서브에이전트는 상위 에이전트의 모델과 기능, 상위 에이전트에 표시되는 도구를 상속합니다. `a13n-harness-ui config subagents`로 내장 서브에이전트 목록을 확인합니다. 특정 에이전트에만 내장 역할 하나를 연결하려면 `- markdown: subagent-builtin-explorer`를 해당 에이전트의 `subagents` 목록에 추가합니다.

## 동적 서브에이전트와 결과 전달

`spawn_subagent`를 활성화하면 루트 대화에서 필요할 때마다 현재 대화의 모델로 작업에 맞는 서브에이전트를 만들 수 있습니다. 이렇게 만든 서브에이전트는 하위 에이전트를 두지 않습니다.

```yaml title="a13n-harness-ui.yaml"
subagents:
  dynamic:
    enabled: true
```

- `agent_creation.allowed_models`가 비어 있어도 미리 선언한 서브에이전트와 동적으로 생성한 서브에이전트 모두 상위 에이전트가 실제로 사용하는 모델을 쓸 수 있습니다. 다른 모델도 허용하려면 `allowed_models`에 모델 ID를 추가합니다. `spawn_subagent` 호출 시 `model`을 생략했을 때 다른 모델을 사용하려면 `agent_creation.default_model`에 이 ID 중 하나를 지정합니다.
- 모델이나 에이전트의 **When to use**에 어떤 작업에 적합한지 작성합니다. 상위 에이전트는 동적 서브에이전트에 사용할 모델을 선택하거나 미리 선언한 에이전트에 작업을 위임할 때 이 설명을 참고합니다.
- 동적 서브에이전트는 상위 에이전트의 도구와 실행 환경을 상속합니다. 이전 대화 기록 없이 시작하며 최종 결과를 상위 에이전트에 자동으로 전달합니다.
- 에이전트는 `subagent_info`, `wait_subagent`, `steer_subagent`, `resume_subagent`로 실행 중인 하위 에이전트를 관리합니다.

## Markdown으로 서브에이전트 작성하기

상위 에이전트의 모델과 기능은 그대로 사용하면서 특정 작업에 맞는 지침을 주거나 사용할 도구를 제한하려면 `subagents/` 아래에 Markdown 파일을 작성합니다.

```markdown title="subagents/investigator.md"
---
name: investigator
description: Trace a bounded repository question and report evidence.
instruction: Use for focused read-only discovery before implementation.
tools: [glob, grep, ls, view]
---

Find the relevant implementation and tests. Return exact file paths and explain
how the pieces connect. Do not modify files.
```

`agents/coder.yaml`에서 이 서브에이전트를 참조합니다.

```yaml
subagents:
  - markdown: subagent-investigator
```

## 기존 에이전트를 서브에이전트로 참조하기

서브에이전트에 별도의 모델이나 기능, MCP 서버가 필요하면 일반 에이전트와 마찬가지로 `agents/*.yaml` 파일에 정의하고 ID로 참조합니다. `name`과 `instructions`는 해당 에이전트 파일에서 가져옵니다.

```yaml title="agents/coder.yaml"
subagents:
  - agent: agent-specialist
```

## 에이전트 지침과 공통 지침

- **`instructions`:** 에이전트 YAML 파일에 정의합니다.
- **전역 `AGENTS.md`:** Harness UI 설정 디렉터리에 둡니다. 루트 대화와 하위 대화 모두에 이 지침이 추가됩니다.
- **프로젝트 `AGENTS.md`:** Harness UI가 현재 워크스페이스의 루트에서 자동으로 찾습니다.

## 도구 검색 그룹

대규모 MCP 서버를 연결하는 등 에이전트가 사용할 수 있는 도구가 많으면 에이전트에 `tool_search` 그룹을 설정합니다. 에이전트가 도구를 검색할 때만 해당 도구의 스키마를 불러오므로 도구 권한을 변경하지 않고도 프롬프트 토큰 사용량을 줄일 수 있습니다.

호스트 도구를 그룹화하려면 **호스트 도구**에서 **브라우저** 또는 **일정**을 선택합니다. 호스트 도메인마다 다른 소스가 없는 별도 그룹이 필요합니다. 그룹은 해당 도구를 사용할 수 있는 루트 실행에서만 표시됩니다. 예를 들어 `tool_search.groups.web: {description: Browser automation, host: browser}`는 브라우저 도구를 `web` 그룹으로 묶습니다. `tools` 목록을 직접 지정할 때는 `web__browser_observe`와 같은 이름을 사용합니다.

## 에이전트 파일 참조

| 필드                             | 기본값 | 용도                                                                                 |
| -------------------------------- | ------ | ------------------------------------------------------------------------------------ |
| `id`, `name`                     | 필수   | `agent-`로 시작하는 고유 ID와 표시 이름입니다.                                       |
| `model`                          | 필수   | 저장된 모델의 ID입니다.                                                              |
| `instructions`                   | `""`   | 에이전트의 역할을 지정하는 프롬프트입니다.                                           |
| `capabilities`                   | `[]`   | 활성화할 기능입니다(`dynamic_environment`, `web`, `skills` 등).                      |
| `tools`                          | `null` | 목록에 있는 이름과 정확히 일치하는 도구만 에이전트에 표시합니다. 생략할 수 있습니다. |
| `subagents`                      | `[]`   | `markdown:` 또는 `agent:`로 지정한 하위 에이전트 목록입니다.                         |
| `mcp_servers`, `harness_plugins` | `null` | 선택한 MCP 서버 ID(`null`이면 기본값 상속)와 플러그인 ID입니다.                      |
| `tool_search`                    | `null` | 도구 검색 그룹을 설정합니다. 생략할 수 있습니다.                                     |
