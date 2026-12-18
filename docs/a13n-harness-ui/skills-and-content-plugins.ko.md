---
title: 스킬과 콘텐츠 플러그인
description: 재사용 가능한 절차를 스킬로 만들어 에이전트를 확장하고 Git 기반 콘텐츠 플러그인으로 서브에이전트와 워크플로를 배포합니다.
---

\*\*스킬(Skill)\*\*은 재사용할 절차를 `SKILL.md` 지침 파일이 있는 디렉터리로 묶은 것입니다. 스킬은 필요할 때 불러옵니다. 모델은 먼저 카탈로그의 짧은 설명을 보고 해당되는 작업이 생겼을 때 전체 `SKILL.md`를 읽습니다.

\*\*콘텐츠 플러그인(Content Plugin)\*\*은 여러 스킬과 전문화한 서브에이전트 역할을 버전 관리되는 Git 저장소로 묶습니다. 팀원은 명령 하나로 설치할 수 있습니다.

## 스킬 활성화

현재 에이전트의 YAML 설정(`agents/` 디렉터리)에 `skills` 기능이 등록되어 있는지 확인합니다.

```yaml title="agents/default.yaml"
capabilities:
  - capability: dynamic_environment
  - capability: skills
    configuration:
      roots: []  # Automatically discover from project and user directories
```

설정을 검증합니다.

```bash
a13n-harness-ui config validate
```

TUI(`a13n-harness-ui`)를 시작합니다. 입력창에 `$`를 입력해 대화형 스킬 선택기를 열거나 이름으로 직접 사용합니다.

```text
Use $harness-ui-configuration to review how Model configuration files are structured.
```

실행이 시작되면 에이전트는 선택한 스킬 카탈로그를 확인하고 파일 도구로 `SKILL.md` 전체를 읽어 지침을 따릅니다.

### 첫 스킬 작성

사용자 지정 스킬에는 디렉터리와 Markdown 파일 하나면 됩니다. 호스트에 `~/.agents/skills/change-summary/SKILL.md`를 만듭니다.

```markdown title="~/.agents/skills/change-summary/SKILL.md"
---
name: change-summary
description: Summarize code changes and git commits cleanly for pull request reviews.
---

When asked to summarize code changes, structure your output into three distinct sections:

1. **Architectural Intent**: High-level summary of what changed and why.
2. **Key Modifications**: Grouped bullet points covering altered modules and interfaces.
3. **Validation & Risks**: List of tests executed, edge cases considered, and potential regressions.

Ask clarifying questions if git diff context is incomplete rather than assuming behavior.
```

TUI에서 새 실행을 시작하고 `$change-summary`를 입력한 뒤 Git diff를 전달합니다. 에이전트가 사용자 지정 지침을 참고해 응답을 구성합니다.

스킬을 특정 저장소에만 적용하려면 `<project-root>/.agents/skills/change-summary/SKILL.md`에 둡니다.

## 콘텐츠 플러그인 설치

콘텐츠 플러그인은 스킬과 Markdown으로 정의한 서브에이전트를 Git 저장소에 묶습니다.

1. 유효한 플러그인 매니페스트가 있는 Git 저장소를 찾습니다.
2. CLI에서 플러그인을 설치합니다.

```bash
a13n-harness-ui plugin install https://github.com/example-org/team-agent-plugins.git
```

플러그인을 개발하는 도중 로컬 디렉터리에서 설치하려면 대신 로컬 파일 시스템 경로를 전달합니다.

```bash
a13n-harness-ui plugin install /path/to/my-plugin-repo
```

설치를 확인합니다.

```bash
a13n-harness-ui plugin list --format json
```

플러그인의 스킬은 TUI와 WebUI의 `$` 자동 완성 메뉴에서 즉시 사용할 수 있습니다.

## 플러그인이 제공하는 서브에이전트 사용

콘텐츠 플러그인은 보안 감사, 문서 작성, 코드 검토 같은 전문 역할을 Markdown 서브에이전트로 제공할 수 있습니다. 기본 에이전트에서 이러한 역할을 쓰려면 에이전트 YAML에서 서브에이전트 ID를 참조합니다.

```yaml title="agents/default.yaml"
subagents:
  - markdown: subagent-security-reviewer
```

`a13n-harness-ui config validate`로 검증합니다. 이제 기본 에이전트가 해당 서브에이전트에 전문 작업을 맡길 수 있습니다.

## 콘텐츠 플러그인 제거

플러그인을 제거하고 로컬 환경에 설치된 파일을 지우려면 다음 명령을 실행합니다.

```bash
a13n-harness-ui plugin uninstall plugin-review
```

`a13n-harness-ui plugin list`에 더 이상 표시되지 않는지 확인합니다.

## 콘텐츠 플러그인 저장소 작성

다음 세 단계로 배포할 콘텐츠 플러그인 저장소를 준비합니다.

1. Git 저장소 루트에 `.agents/plugins/marketplace.yaml`을 만듭니다.

```yaml title=".agents/plugins/marketplace.yaml"
schema_version: "1"
name: Team Workflows
plugins:
  - path: ./plugins/engineering
```

2. 플러그인 매니페스트를 `plugins/engineering/.a13n-plugin/plugin.yaml`에 만듭니다.

```yaml title="plugins/engineering/.a13n-plugin/plugin.yaml"
schema_version: "1"
kind: content_plugin
id: plugin-engineering-tools
name: Engineering Workflows
version: "1.0.0"
description: Standardized engineering review skills and specialized auditor subagents.
skills: ./skills
subagents: ./subagents
```

3. 스킬 디렉터리는 `plugins/engineering/skills/` 아래에(예: `skills/change-summary/SKILL.md`), 서브에이전트 Markdown 파일은 `plugins/engineering/subagents/` 아래에 둡니다.

파일을 Git에 커밋하고 팀에 저장소 URL을 전달합니다.

### 마켓플레이스 필드

| 필드             | 설명                                         | 요구 사항                      |
| :--------------- | :------------------------------------------- | :----------------------------- |
| `schema_version` | 매니페스트 형식 버전                         | `"1"`                          |
| `name`           | 사람이 읽을 수 있는 마켓플레이스 컬렉션 이름 | 1~256자                        |
| `plugins`        | 포함할 플러그인의 상대 경로 배열             | 플러그인 경로가 하나 이상 필요 |

### 매니페스트 필드

| 필드             | 설명                                       | 요구 사항                                     |
| :--------------- | :----------------------------------------- | :-------------------------------------------- |
| `schema_version` | 플러그인 매니페스트 형식 버전              | `"1"`                                         |
| `kind`           | 플러그인 유형                              | `content_plugin`                              |
| `id`             | 하이픈을 사용할 수 있는 고유 영숫자 식별자 | 소문자 문자열(예: `plugin-engineering-tools`) |
| `name`           | UI 메뉴에 표시되는 제목                    | 1~256자                                       |
| `version`        | 시맨틱 버전 문자열                         | 예: `"1.0.0"`                                 |
| `description`    | 플러그인이 제공하는 기능 요약              | 1~4096자                                      |
| `skills`         | 스킬 하위 디렉터리가 있는 상대 경로        | 서브에이전트를 제공하면 생략 가능             |
| `subagents`      | `.md` 서브에이전트 정의가 있는 상대 경로   | 스킬을 제공하면 생략 가능                     |

## 자동 검색 경로와 우선순위

여러 스킬의 이름이 같으면 Harness UI는 다음 순서로 선택합니다.

1. `capabilities.skills.configuration.roots`에 명시한 경로(가장 높은 우선순위).
2. 프로젝트 작업 디렉터리의 `<project-root>/.agents/skills/`.
3. 설치한 콘텐츠 플러그인(등록 순서).
4. 사용자 전역 스킬 `~/.agents/skills/`.
5. 내장 시스템 설정 스킬(가장 낮은 우선순위).

프로젝트 안에서 작업할 때 저장소별 지침이 사용자 및 시스템 기본값에 우선합니다.

## 스킬 루트 직접 지정

표준 위치 밖의 스킬 디렉터리를 마운트하려면 에이전트 기능 설정에 절대 경로를 나열합니다.

```yaml
capabilities:
  - capability: skills
    configuration:
      roots:
        - /shared/enterprise/team-skills
```

Harness UI가 실행 시 디렉터리를 색인하고 스킬을 카탈로그에 합칩니다.

## 내장 설정 스킬

Harness UI에는 `harness-ui-configuration`이라는 내장 스킬이 포함되어 있습니다. 외부 웹에 접속하지 않고도 에이전트가 오프라인 문서와 설정 색인을 읽을 수 있습니다.

모델 제공업체 설정, YAML 매개변수 수정, 실행 정책 조정이 필요할 때 `$harness-ui-configuration`을 입력하면 에이전트가 설치된 릴리스에 맞는 운영 문서를 참고할 수 있습니다.

## 사용자 및 플러그인 파일 마운트

스킬을 활성화하면 Harness UI는 전용 읽기 전용 파일 마운트로 에이전트에 `~/.agents/skills`를 노출합니다. 에이전트에 사용자 홈 디렉터리 전체에 대한 접근 권한을 주지 않고 지침을 읽게 할 수 있습니다. 설치한 콘텐츠 플러그인에도 격리된 읽기 전용 마운트를 사용합니다.

## 스킬 검색 문제 해결

사용자 지정 스킬이 자동 완성 메뉴에 표시되지 않으면 다음 사항을 확인합니다.

1. **기능 확인:** 실행 중인 에이전트의 YAML에 `capability: skills`가 선언되어 있는지 확인합니다.
2. **YAML 검증:** `a13n-harness-ui config validate`를 실행해 구문 오류를 확인합니다.
3. **디렉터리 구조 확인:** `SKILL.md`가 대문자 이름으로 지정되어 있고 이름이 있는 디렉터리에 들어 있는지 확인합니다(예: `my-skill/SKILL.md`).
4. **우선순위 확인:** 같은 이름의 다른 스킬이 선택된다면 위 검색 순서에서 어떤 디렉터리가 먼저인지 확인합니다.
