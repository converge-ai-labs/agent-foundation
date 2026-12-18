---
title: 스킬 탐색과 사용
sidebarTitle: 스킬
description: Harness에서 재사용할 절차를 SKILL.md로 패키징하고, 워크스페이스와 조직의 스킬 디렉터리를 스캔하고, 실행별로 모델에 공개할 스킬을 지정하는 방법을 알아봅니다.
---

**스킬**은 `.agents/skills/<name>/SKILL.md`를 중심으로 재사용할 지침과 보조 자료를 묶은 패키지입니다. `SkillsCapability()`는 사용 가능한 스킬의 이름과 설명을 담은 카탈로그를 모델 지침에 추가합니다. `DynamicEnvironmentCapability`를 사용하면 모델이 필요할 때 `view`로 `SKILL.md`를 읽을 수 있습니다.

## 스킬 추가 및 실행

<span id="add-a-skill"></span>

`.agents/skills/<name>/SKILL.md`에서 작업 절차를 설명하는 본문 위에 YAML 프런트 매터(`name`, `description`)를 작성합니다.

```markdown title=".agents/skills/code-review/SKILL.md"
---
name: code-review
description: Review a code change for correctness and maintainability.
---

# Code review

Report findings with file paths.
```

에이전트를 빌드할 때 `SkillsCapability()`와 `DynamicEnvironmentCapability(...)`를 추가합니다. 필요하면 `RunBindings.skill_selection`으로 탐색한 스킬 중 이번 실행(Run)에 바인딩할 스킬을 제한할 수 있습니다.

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.capabilities import SkillsCapability
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

agent = HarnessBuilder().build(
    AgentSpec(model="openai-responses:gpt-5"),
    output_type=str,
    capabilities=(
        SkillsCapability(),
        DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
    ),
)

result = await agent.run(
    "Review the latest diff.",
    environment=workspace_source,  # see Environments: PreparedSource
    bindings=RunBindings.embedded(skill_selection=frozenset({"code-review"})),
)
```

| `RunBindings.skill_selection` | 실행에 바인딩되는 카탈로그                                                                       |
| ----------------------------- | ------------------------------------------------------------------------------------------------ |
| `None`(기본값)                | 탐색한 스킬 중 이름 중복을 처리한 후 남은 모든 스킬                                              |
| 비어 있지 않은 `frozenset`    | 이름을 지정한 스킬만 포함합니다. 해당 이름이 없으면 `skill_selection_unknown` 오류가 발생합니다. |
| `frozenset()`                 | 스킬을 바인딩하지 않습니다.                                                                      |

## 조직의 스킬 소스와 파일 준비 훅 추가

`SkillManager`로 공유 스킬 루트(`FileSkillSource`)를 추가하거나 탐색 전에 스킬 파일을 준비하는 `SkillMaterializer` 훅을 등록합니다.

```python
from a13n_harness.capabilities import FileSkillSource, SkillManager, SkillsCapability

manager = SkillManager.default(
    additional_sources=(
        FileSkillSource("organization", ("/environment/shared/skills",), required=True),
    )
)
capability = SkillsCapability(manager)
```

여러 소스에 같은 이름의 스킬이 있으면 기본적으로 나중에 등록한 소스가 우선합니다. 중복을 허용하지 않으려면 `SkillsPolicy(conflict="error")`를 전달합니다.

## 호스트 코드에서 카탈로그 스캔

- **`FileOperator` 직접 사용:** `await manager.scan(files=files)`는 `tuple[SkillCatalogItem, ...]`을 반환합니다.
- **이미 진입한 `BoundEnvironment` 사용:** `catalog = await manager.scan_environment(environment=env)`를 실행하면 `BoundSkillCatalog`를 받습니다. 비동기 작업 후에 앞서 확인한 경로를 다시 사용하려면 먼저 `catalog.require_current(env)`를 호출합니다.

## 필요할 때만 스킬 표시

에이전트에 전문 스킬이 많다면 특정 도구에 연결된 절차는 초기 프롬프트에서 빼고, 에이전트가 해당 도구나 명령을 호출할 때만 절차를 검토하도록 설정할 수 있습니다.

`SKILL.md` 프런트 매터에 `expose-in-instructions: false`를 추가하고 `triggers`에 규칙을 하나 이상 지정합니다. 여러 규칙은 **OR** 조건으로 적용됩니다. 규칙이 하나라도 일치하면 실행을 일시 중지해 모델이 `SKILL.md`를 읽고 호출 내용을 검토한 뒤 진행할 수 있도록 합니다.

```markdown title=".agents/skills/site-release/SKILL.md"
---
name: site-release
description: Build and publish documentation releases safely with site-cli.
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
  - shell: [site-cli, build]
  - path: docs/**
  - tool: mcp/linear/*
  - tool_group: site-release
---

# Site release

Run preflight checks before publishing and link the release issue in Linear.
```

모델이 `SKILL.md` 전체를 읽고 나면 문서가 현재 모델 컨텍스트에 남아 있는 동안 해당 스킬의 모든 트리거를 추가 검토 없이 통과합니다. 모델은 `view`로 한 페이지 이상에 걸쳐 파일 끝까지 읽거나, `read_skill`을 호출하거나, 검토 응답에 포함된 본문을 읽을 수 있습니다. 숨긴 스킬도 일반 스킬과 같은 경로로 읽을 수 있습니다. Markdown용 `view`의 확대된 읽기 한도와 콜드 스타트 시 내용 보존 정책도 그대로 적용됩니다.

### 셸 명령 트리거

`shell` 트리거는 `environment.shell_exec` 호출에서 경로를 제외한 실행 파일 이름을 확인합니다. 필요하면 하위 명령의 앞부분도 최대 4개 토큰까지 지정해 문자 그대로 일치하는지 확인할 수 있습니다. 목록(`[site-cli, publish]`)과 공백으로 구분한 문자열(`site-cli publish`)을 모두 지원합니다. 하위 명령을 여러 개 지정하려면 `- shell:` 항목을 여러 줄로 작성합니다.

| `shell_exec`에서 실행하는 명령            | `shell: [site-cli, publish]` 일치 여부 | 설명                                                                                  |
| ----------------------------------------- | -------------------------------------- | ------------------------------------------------------------------------------------- |
| `site-cli publish --prod`                 | 일치                                   | 실행 파일 이름과 하위 명령의 앞부분이 정확히 일치합니다.                              |
| `TOKEN=1 /usr/local/bin/site-cli publish` | 일치                                   | 앞에 있는 환경 변수 할당문과 디렉터리 경로를 제거합니다.                              |
| `cd web && env -- site-cli publish 2>&1`  | 일치                                   | 따옴표 밖의 `&&`/`\|`/`;`/줄바꿈을 기준으로 명령을 나누고 리디렉션은 무시합니다.      |
| `site-cli build`                          | 불일치                                 | 하위 명령이 다릅니다. 이 명령도 포함하려면 `- shell: [site-cli, build]`를 추가합니다. |
| `site-cli --verbose publish`              | 불일치                                 | `publish` 앞에 전역 플래그가 있습니다. 이 경우 `- shell: site-cli`를 사용합니다.      |
| `echo "site-cli publish"`                 | 불일치                                 | 따옴표로 묶인 문자열 인수입니다.                                                      |
| `cat <<'EOF'\nsite-cli publish\nEOF`      | 불일치                                 | 히어 문서(here-doc)의 본문은 건너뜁니다.                                              |
| `sh -c "site-cli publish"`                | 불일치                                 | 래퍼나 서브셸에 전달된 문자열을 명령으로 풀어 해석하지 않습니다.                      |

하위 명령 앞에 전역 플래그를 자주 쓰는 CLI이거나 하나의 스킬이 해당 실행 파일의 모든 명령을 다룬다면 하위 명령을 생략합니다(`- shell: site-cli`). 숨긴 CLI 스킬은 `<available-skills>`에 표시되지 않으므로 모델이 해당 실행 파일의 존재를 알 수 있도록 짧은 안내를 덧붙입니다. 예를 들어 에이전트 지침이나 간단한 소개용 스킬에 설치된 CLI 목록을 넣을 수 있습니다.

### MCP 도구, 접두사, Tool Search 프록시

`tool` 트리거는 권한 검사에 사용하는 도구의 표준 식별자(`tool_id`)와 대조합니다. 표시 이름을 바꾸는 래퍼를 적용해도 이 식별자는 그대로 유지됩니다.

- **내장 도구:** `filesystem.edit`, `filesystem.*`처럼 점으로 구분한 네임스페이스를 사용합니다.
- **MCP 서버:** `mcp/<source_id>/<tool_name>` 또는 `mcp/<source_id>/*`를 사용합니다. `<source_id>`는 `MCPServer.id`입니다. 예를 들어 `MCPServer(id="linear")`의 도구 식별자는 `mcp/linear/create_issue`와 같은 형식입니다.
- **함수 또는 커넥터 도구 모음:** `tool/<source_id>/<tool_name>` 또는 `tool/<source_id>/*`를 사용합니다.

다음 두 가지 구성에서는 트리거 규칙을 그대로 사용할 수 있습니다.

- **접두사를 붙이거나 이름을 바꾼 MCP 도구:** MCP 도구 모음을 `PrefixedToolset`이나 `RenamedToolset`으로 감싸면 모델에 표시되는 이름(`lin_create_issue`)만 바뀝니다. Harness는 `tool_id`를 확인할 때 이 표준 래퍼를 벗겨 내므로 `- tool: mcp/linear/*` 규칙이 그대로 일치합니다. 도구 이름을 바꾸는 커스텀 래퍼를 사용한다면 먼저 소스를 `ToolIdentityToolset`으로 감쌉니다. 업스트림 MCP 서버 자체가 `tools/list`에서 접두사가 붙은 이름을 반환한다면 서버가 반환한 이름이나 `mcp/<source_id>/*`를 사용합니다.
- **Tool Search 프록시(`ToolSearchCapability`):** 바깥쪽 프록시 호출(`call_tool`)을 제외하고 실제 대상 도구(`mcp/linear/*`)를 지정합니다. 읽기 전용 탐색 호출(`discover_tools`, `describe_tool`)은 중단 없이 진행됩니다. 모델이 규칙과 일치하는 대상을 `call_tool`로 호출하면 Harness는 대상 도구에 검토 절차를 적용하고 `call_tool`을 통해 구조화된 검토 체크포인트를 바로 반환합니다. `CodeActCapability` 내부에서도 같은 기준을 적용합니다.

`- tool_group: site-release`를 사용하면 해당 이름의 [Tool Search](tool-search.md) 프록시 그룹에 속한 모든 대상이 규칙과 일치합니다. 그룹 이름은 대소문자를 구분하며 ASCII 영문자, 숫자, 밑줄, 하이픈으로 구성된 1~32자 문자열입니다. 영문자로 시작하고 `__`는 사용하지 않습니다. 서로 관련된 함수 도구나 MCP 도구만 작은 그룹으로 묶고, 같은 워크플로에서 쓰는 CLI 명령은 별도의 `shell` 규칙으로 지정합니다. 호출 한 번에 스킬 한두 개만 일치하도록 구성하는 것이 좋습니다. 짧은 스킬 하나만 일치하면 `reject_and_inline`으로 별도의 읽기 호출을 줄일 수 있습니다. 그룹 범위가 넓어 수십 개의 스킬이 일치하면 검토를 위해 요청과 응답을 여러 번 주고받아야 하며, 체크포인트에 나열할 수 있는 읽기 대상 수를 초과할 수 있습니다.

### Python에서 공개 범위와 전달 방식 설정

`SkillsCapability`에서 에이전트 전체에 적용할 카탈로그 공개 범위와 전달 방식, 스킬별 재정의 규칙을 설정합니다.

```python
from a13n_harness.capabilities import (
    ShellCommandTrigger,
    SkillCatalogExposure,
    SkillGatePolicy,
    SkillOverride,
    SkillsCapability,
    SkillTriggerOverride,
    ToolGroupTrigger,
    ToolTrigger,
)

capability = SkillsCapability(
    exposure=SkillCatalogExposure(mode="untriggered"),
    gate=SkillGatePolicy(delivery="reject_and_inline", max_inline_bytes=12_000),
    overrides={
        "site-release": SkillOverride(
            trigger_override=SkillTriggerOverride.append(
                ShellCommandTrigger.command("site-cli preview"),
                ToolTrigger(tool_id="mcp/linear/*"),
                ToolGroupTrigger(group="site-release"),
            ),
        ),
    },
)
```

- **공개 모드:** `mode`를 생략하면(`None`) 각 스킬의 `expose-in-instructions` 필드를 따릅니다. `untriggered`를 전달하면 실제로 적용되는 트리거가 없는 스킬만 표시합니다. `all`, `none`, `selected`(`names=...`)로 표시할 범위를 직접 지정할 수도 있습니다.
- **전달 모드:** `reject`(기본값)는 실행을 일시 중지하고 `view`나 `read_skill`로 읽을 `SKILL.md` 경로를 반환합니다. `reject_and_inline`은 스킬이 하나만 일치하고 파일 크기가 `max_inline_bytes`(최대 `20,000`바이트) 이내이면 검토 체크포인트에 `SKILL.md` 전체를 포함합니다. `off`는 트리거에 따른 일시 중지를 비활성화합니다.
- **재정의 모드:** 스킬별 `trigger_override`는 `inherit`(기본값), `none`(트리거 삭제), `replace`, `append` 중에서 선택합니다. 트리거를 추가할 때는 중복을 제거하고 스킬당 최대 128개까지 허용합니다. `SkillGatePolicy`에서는 한 번의 실행에서 같은 스킬이 호출을 연속으로 차단할 수 있는 횟수(`max_blocks_per_skill`, 기본값 4)와 체크포인트마다 나열할 검토 대상 수(`max_skills_per_checkpoint`, 기본값 8)를 설정합니다.

호출이 규칙과 일치하면 `code: "skill_review_required"`와 `executed: false`가 담긴 안내용 체크포인트를 성공 응답으로 반환합니다. 모델은 나열된 경로에서 `SKILL.md`를 읽거나 응답에 포함된 본문을 읽고, 보조 파일이 필요한지 확인한 다음 호출을 그대로 다시 보내거나 수정합니다. 실제 호출을 진행할 때도 도구 실행 권한을 검사합니다. Live 실시간 세션에서는 카탈로그와 읽기 도구를 제공하되 트리거로 실행을 일시 중지하지 않습니다.

CodeAct에서는 중첩 호출이 규칙과 일치하면 `paused_for_skill_review` 상태로 현재 코드 실행을 중단합니다. 앞서 실행한 호출이나 병렬 호출은 이미 외부 상태를 변경했을 수 있습니다. `completed_calls`와 스킬 지침을 확인해 남은 작업을 판단합니다. `run_code`는 인라인 인터프리터를 초기화하지만 명시적으로 저장한 값은 유지합니다.

## 대규모 카탈로그 운영

`SkillsPolicy.max_skills`의 기본값은 2,048이며 최대 10,000까지 지정할 수 있습니다. `SkillManager.default(policy=...)`는 워크스페이스 루트에도 같은 한도를 적용하되, `README.md` 같은 파일을 위한 공간을 남기도록 항목 수 한도의 하한을 256으로 설정합니다. 프롬프트를 짧게 유지하려면 `SkillCatalogExposure(mode="untriggered")`를 사용하거나 표시할 스킬을 소수만 직접 지정합니다. 호스트에서 이미 패키지 매니페스트를 검증한다면 `ManifestSkillSource`를 전달해 기존 카탈로그 항목을 재사용하고 해당 마운트를 열 때 파일을 배치할 수 있습니다.

```python
from a13n_harness.capabilities import SkillCatalogExposure, SkillsCapability, SkillsPolicy
from a13n_harness.capabilities.skills import ManifestSkillSource, SkillCatalogItem, SkillManager

source = ManifestSkillSource(
    source_id="organization",
    roots=("/workspace/org-skills",),
    items=(
        SkillCatalogItem(
            name="site-release",
            description="Release the documentation site.",
            path="/workspace/org-skills/site-release",
        ),
    ),
)
capability = SkillsCapability(
    manager=SkillManager((source,), policy=SkillsPolicy(max_skills=5_000)),
    exposure=SkillCatalogExposure(mode="untriggered"),
)
```

실행 환경을 사용하는 에이전트에서 카탈로그를 완전히 숨기려면 `SkillsPolicy(max_skills=5_000, preparation="background")`와 `SkillCatalogExposure(mode="none")`를 설정합니다. 스킬별 공개 범위 재정의와 MCP 스킬 서버는 설정하지 않습니다. 첫 모델 요청과 동시에 카탈로그 스캔과 트리거 준비를 진행합니다. 첫 도구 호출은 준비가 끝날 때까지 기다리며, 준비 중 오류가 발생하면 도구를 실행하기 전에 오류를 알립니다. 텍스트로만 응답하는 경우에는 카탈로그 준비를 기다리지 않고 실행을 마칠 수 있습니다. 프롬프트에 스킬을 포함하거나 추론을 시작하기 전에 준비 오류를 확인하려면 기본 모드인 `eager`를 유지합니다.
