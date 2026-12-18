---
title: 스킬
description: 재사용 가능한 SKILL.md 패키지를 압축 파일이나 GitHub 저장소에서 Service 워크스페이스로 가져오고, 에이전트에 스킬 버전을 고정하고, 배포 모드를 선택합니다.
---

스킬로 에이전트에 재사용할 수 있는 지침과 참고 파일을 제공합니다. 에이전트는 카탈로그에서 짧은 소개를 보고 필요할 때 관련 `SKILL.md`를 읽습니다. 이 페이지에서는 로컬 파일에 있는 릴리스 노트 스킬을 가져와 에이전트 실행에 사용하는 과정을 설명합니다.

스킬을 가져오려면 워크스페이스의 `write` 권한이 필요하고, 가져온 워크스페이스 스킬을 로드하려면 [기본 실행 환경](environments.md)이 필요합니다. 워크플로에 필요한 [도구](tools.md)는 별도로 설정합니다. 카탈로그와 필요시 스킬을 읽는 방식은 [Harness 스킬](../a13n-harness/skills.md)을 참고하세요.

## 기본 제공 스킬

에이전트에 Service 운영 지침을 제공하려면 에이전트의 **Skills**에서 **platform-operations**를 선택하고 리비전을 저장합니다. 에이전트 설정의 해당 부분은 다음과 같습니다.

```json
{"builtin_skills": ["platform-operations"]}
```

관련 [플랫폼 도구](tools.md#platform-tools)도 활성화합니다. 스킬은 작업 절차를 안내하고, 도구 세트는 실행 권한을 부여합니다.

`GET /api/v1/builtin-skills`는 릴리스에 포함된 스킬을 나열합니다. Console에서 스킬을 열면 `SKILL.md`, 참고 자료, 배포 인스턴스의 카탈로그를 살펴보고 원본을 미리 보거나 ZIP을 다운로드할 수 있습니다. 기본 제공 스킬은 배포와 함께 갱신되며 워크스페이스 ID나 별도의 리비전 기록이 없습니다. 플랫폼 패키지에는 `schemas/agent-config.json`과 `instance/catalog.json`이 포함됩니다.

사용자 지정 복제본과 동적으로 생성된 하위 에이전트를 포함한 모든 에이전트는 권한이 부여된 파일 도구를 통해 읽기 전용 호스트 마운트 `/platform-skills`와 `/platform-instance`에서 선택한 기본 제공 스킬을 읽습니다. 이때 기본 실행 환경은 필요하지 않습니다. 가져온 워크스페이스 스킬은 `skill_sync`를 통해 기본 실행 환경에 동기화합니다. 함께 선택한 기본 제공 스킬과 가져온 스킬에는 서로 다른 이름이 선언되어 있어야 합니다.

## 패키지 형식

패키지 디렉터리를 만들고 다음 내용을 `SKILL.md`로 저장합니다.

```markdown title="SKILL.md"
---
name: release-notes
description: Write release notes from a supplied list of merged pull requests.
---

# Release notes

1. Read the supplied pull-request titles and descriptions.
2. Group changes under Features, Fixes, and Maintenance; omit empty groups.
3. Write one concise bullet per change and include its supplied PR number.
4. Ask for missing source details instead of inventing changes or PR numbers.
```

해당 디렉터리에서 Python 3으로 ZIP을 만듭니다.

```sh
python -m zipfile -c release-notes.zip SKILL.md
```

참고 파일을 함께 넣고 `SKILL.md`에서 상대 경로로 참조할 수 있습니다. `SKILL.md`는 압축 파일의 루트 또는 압축 파일 내 유일한 최상위 디렉터리에 둡니다. 파일은 UTF-8로 인코딩하고 YAML 프런트매터에 `name`과 `description`을 넣습니다.

선언한 이름은 모델에 표시되는 스킬 이름이자 디렉터리 경로의 한 구성 요소가 됩니다. `release-notes`처럼 여러 플랫폼에서 사용할 수 있는 이름을 정합니다. UTF-8 기준 255바이트 이하여야 하며, 경로 구분자, `.` 또는 `..`, 예약된 장치 이름이나 예약된 파일명 문자는 사용할 수 없습니다.

| 패키지 제한           | 최대값     |
| --------------------- | ---------- |
| 파일 수               | 1000       |
| 파일 하나의 크기      | 8 MiB      |
| 압축을 푼 패키지 크기 | 32 MiB     |
| `SKILL.md`            | 256 KiB    |
| 상대 경로             | 1024바이트 |

압축 파일 안의 파일에는 상대 경로를 사용하고, 비압축(stored) 또는 deflate 방식으로 저장해야 합니다. 링크와 암호화된 항목은 허용하지 않습니다. 업로드 엔드포인트에는 별도 크기 제한인 `objects.upload_bytes`가 적용되며, 기본값은 8 MiB입니다.

## 스킬 추가하기

1. Console에서 **Skills → Import skill**을 열고 `release-notes.zip`을 선택합니다. 공개 GitHub 저장소의 디렉터리를 가져올 수도 있습니다.
2. 에이전트를 열고 가져온 스킬을 선택한 뒤 리비전을 저장합니다. 저장하면 스킬의 정확한 리비전이 고정됩니다.
3. [기본 실행 환경](environments.md)이 있는 대화를 시작합니다. 병합된 PR 설명을 몇 개 제공하고 에이전트에 `release-notes`를 사용하도록 요청합니다.
4. 실행을 확인합니다. 에이전트가 `SKILL.md`를 읽고 제공한 입력을 바탕으로 변경 사항을 분류한 릴리스 노트를 작성해야 합니다.

HTTP로 연동하려면 먼저 [ZIP을 업로드](files-and-webhooks.md#uploads)하고 응답의 `upload_id`를 저장합니다. 아래 본문의 `upl_...`을 해당 ID로 바꿔 `POST /api/v1/skills`로 보냅니다.

```json
{"source": {"kind": "upload", "upload_id": "upl_..."}}
```

공개 저장소에서 가져오려면 다음 본문에 저장소, ref, 디렉터리를 지정합니다.

```json
{"source": {"kind": "github", "repository": "owner/repo", "ref": "main", "path": "skills/release-notes"}}
```

Service는 GitHub에 익명으로 접근하고 확인한 커밋을 기록합니다. `ref`를 생략하면 기본 브랜치를, `path`를 생략하면 저장소 루트를 사용합니다. 선택 항목인 `commit`을 지정하면 실제로 확인한 커밋과 정확히 일치해야 합니다. 일치하지 않으면 사유 `commit_mismatch`와 함께 `409 conflict`를 반환합니다. 각 GitHub 요청의 제한 시간은 `control.import_timeout`으로 설정합니다.

스킬을 만들기 전에 소스를 확인하려면 같은 본문을 `POST /api/v1/skills/validate`로 보냅니다. 패키지는 저장하지 않으며, 검증한 매니페스트(이름, 설명, 파일 목록, 크기, 다이제스트, 확인한 소스)를 반환합니다. GitHub 소스를 검증할 때도 호출자의 업로드 할당량을 사용합니다.

생성된 스킬의 `id`(`sk_...`)는 URL과 에이전트 설정에서 사용하므로 보관합니다. 리소스의 기본 이름과 설명은 패키지의 프런트매터에서 가져오며 표시용으로 변경할 수 있습니다. 모델에 표시되는 이름은 항상 고정된 `SKILL.md`에서 가져옵니다. 표시 이름을 바꿔도 모델 카탈로그의 스킬 이름은 그대로 유지됩니다.

## 리비전

워크플로를 업데이트하는 방법은 다음과 같습니다.

1. 패키지를 수정하고 `POST /api/v1/skills/{skill_id}/revisions`로 가져옵니다. 본문에 `{source, note?, make_default?}`를 보내고 스킬의 현재 `If-Match`를 사용합니다.
2. 새로 선택할 때 이 리비전을 사용하려면 기본값인 `make_default: true`를 유지합니다. 기본 리비전을 바꾸지 않고 새 리비전을 등록하려면 `false`로 설정합니다.
3. 원하는 스킬 리비전을 선택해 새 에이전트 리비전을 저장합니다. 기존 에이전트 리비전은 이전에 고정한 스킬 리비전을 계속 사용합니다.
4. 같은 간단한 작업을 실행해 새 지침과 결과를 확인합니다.

에이전트 설정의 `skills`에서 `{"skill_id": "sk_...", "revision_id": "rev_..."}`로 스킬 리비전을 선택합니다. `revision_id`를 생략하면 저장 시점의 기본 리비전이 고정됩니다. 현재 기본 리비전과 패키지가 같으면 `201`과 함께 그 리비전을 다시 반환합니다. 이 경우 `make_default` 값과 관계없이 새 리비전을 만들지 않습니다.

| 작업                           | API                                                                                   |
| ------------------------------ | ------------------------------------------------------------------------------------- |
| 리비전 목록을 최신순으로 조회  | `GET /api/v1/skills/{skill_id}/revisions`                                             |
| 기본 리비전 변경               | `POST /api/v1/skills/{skill_id}/revisions/{revision_id}/set-default`                  |
| ZIP 다운로드                   | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/content`                       |
| 패키지의 파일 하나 읽기        | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/files/{path}`                  |
| 표시 이름, 설명 또는 라벨 수정 | `PATCH /api/v1/skills/{skill_id}`                                                     |
| 스킬을 고정한 에이전트 찾기    | `GET /api/v1/agents?skill_id=sk_...`; 특정 리비전만 찾으려면 `skill_revision_id` 추가 |

스킬 목록에는 `label`, `q`, `archived`, `source` 필터를 사용할 수 있습니다. `source`는 기본 리비전의 소스를 기준으로 합니다. 스킬을 보관 처리하면 새 에이전트 리비전에서 선택할 수 없지만, 이미 고정된 리비전은 계속 동작합니다. 보관을 해제하면 다시 편집하고 선택할 수 있습니다. 서로 다른 워크스페이스 스킬이 같은 이름을 선언할 수는 있지만, 한 에이전트가 선택한 스킬 리비전의 선언 이름은 서로 달라야 합니다.

## 카탈로그 표시와 검토 설정하기

하나의 에이전트에서 여러 전문 스킬을 사용한다면 도구나 CLI에 연결된 스킬은 초기 프롬프트에 표시하지 않고, 일치하는 호출이 있을 때 검토 체크포인트를 실행하도록 설정합니다.

### Console에서 설정하기

에이전트의 **Skills** 섹션을 열면 도구 ID를 직접 입력하지 않고도 에이전트 전체 정책과 스킬별 트리거를 관리할 수 있습니다.

1. **Prompt visibility & review**를 펼칩니다. 카탈로그 표시 방식(`Follow each skill`, `Show all skills`, `Hide triggered skills`, `Hide all skills`)과 검토 지침 제공 방식(`Pause and link SKILL.md`, 최대 크기를 지정하는 `Pause and inline short SKILL.md`, `Off`)을 선택합니다.
2. 워크스페이스 스킬이나 기본 제공 스킬의 행에서 **Configure**를 클릭합니다. 해당 스킬의 프롬프트 표시 여부와 트리거 규칙(`Use skill defaults`, `Disable triggers`, `Add to skill defaults`, `Replace skill defaults`)을 재정의할 수 있습니다.
3. **Tool**(도구, 도구 세트, 연결 또는 **Tool Search groups**에서 설정한 프록시 그룹), **Command**(실행 파일과 선택적으로 정확히 일치할 하위 명령), **File path**(`docs/**`) 중 기준을 골라 규칙을 추가합니다.

### 스킬을 CLI 실행 파일 및 MCP 연결과 연동하기

CLI 명령(`- shell: [site-cli, publish]`, `- shell: [site-cli, build]`)이나 저장소 경로(`- path: docs/**`)처럼 여러 환경에서 재사용할 기본값은 [`SKILL.md`에 `expose-in-instructions`와 `triggers`를 추가](../a13n-harness/skills.md#show-skills-on-demand)해 지정합니다. Service는 가져올 때 이 기본값을 변경할 수 없는 스킬 리비전 매니페스트에 기록합니다.

Service는 연결에 속한 도구를 표시용 접두사나 Tool Search의 프록시 모드와 관계없이 워크스페이스의 `connection_id`로 식별합니다(MCP 서버는 `mcp/<connection_id>/*`, 커넥터는 `tool/<connection_id>/*`). 공유하는 `SKILL.md` 패키지는 특정 연결에 종속되지 않도록 작성하고, 에이전트의 `skills` 항목에서 `trigger_override`로 워크스페이스 연결을 지정합니다.

```json
{
  "connection_tools": [
    {"connection_id": "conn_01JLINEAR"}
  ],
  "skill_policy": {
    "instruction_catalog": "untriggered",
    "gate_mode": "reject_and_inline",
    "max_inline_bytes": 12000
  },
  "skills": [
    {
      "skill_id": "sk_01JRELEASE",
      "expose_in_instructions": false,
      "trigger_override": {
        "mode": "append",
        "rules": [
          {"kind": "tool", "tool_id": "mcp/conn_01JLINEAR/*"}
        ]
      }
    }
  ]
}
```

`"mode": "append"`를 사용하면 에이전트가 패키지에 선언된 CLI와 경로 트리거를 유지하면서 워크스페이스의 Linear MCP 연결을 추가합니다. 패키지 기본값을 따르려면 `"inherit"`, 이 에이전트에서 트리거를 끄려면 `"none"`, 규칙 목록을 직접 지정하려면 `"replace"`를 사용합니다.

관련 도구 여러 개에 규칙 하나를 적용하려면 사용자 지정 Tool Search 프록시 그룹을 정의하고 `{"kind": "tool_group", "group": "site-release"}`를 사용합니다. 여러 설치 환경에서 같은 그룹 이름을 사용한다면 패키지의 `shell` 규칙과 함께 `- tool_group: site-release`를 넣습니다. 범위를 좁힌 그룹은 일반적으로 호출당 스킬 한두 개에만 일치합니다. 짧은 스킬 하나만 일치하면 파일을 다시 읽지 않고 내용을 인라인으로 제공할 수 있습니다. 스킬 수십 개를 같은 그룹에 연결하면 검토 횟수가 늘고 체크포인트의 읽기 대상 한도를 넘을 수 있습니다.

스킬 하나에 적용할 수 있는 트리거는 최대 128개입니다. 검토 범위를 조절하려면 `skill_policy.max_blocks_per_skill`(기본값 4) 또는 `skill_policy.max_skills_per_checkpoint`(기본값 8)를 설정합니다. 두 설정 모두 1~32의 정수를 받습니다. 기본 제공 스킬의 경우 `skill_policy.builtin_overrides`에서 선택한 스킬의 이름을 키로 사용해 `expose_in_instructions`와 `trigger_override`를 설정합니다. 한 번의 실행에 한해 `options.overrides`로 `skill_policy`를 교체할 수 있습니다. 검토 체크포인트는 도구 실행 승인과 실행에 앞서 `executed: false`가 포함된 `skill_review_required`를 반환합니다. 에이전트는 지침을 확인하고 호출을 다시 보낼지, 수정할지 결정할 수 있습니다.

## 런타임 동기화

<span id="shared-directories"></span> <span id="isolated-packages"></span> <span id="override-one-run"></span> <span id="publication-and-cleanup"></span>

Service는 기본적으로 에이전트 하나에 워크스페이스 스킬과 기본 제공 스킬을 합해 최대 2,048개까지 허용합니다. `A13N_CONTROL__MAX_AGENT_SKILLS`로 이 한도를 최대 10,000개까지 높일 수 있습니다. 초기 프롬프트의 크기를 줄이려면 `instruction_catalog: "untriggered"` 또는 `"none"`을 사용합니다.

스킬 카탈로그가 크고 변경이 드물다면 패키지를 기본 실행 환경 이미지에 미리 넣거나, 준비된 볼륨을 공유 스킬 루트에 마운트합니다. `skill_sync`를 `{"mode": "shared", "overwrite": false, "cleanup": false}`로 설정하면 Service가 디렉터리를 일괄 검사하고 누락된 스킬의 압축 파일만 가져옵니다. 여러 에이전트가 서로 다른 스킬 리비전을 동시에 정확히 사용해야 한다면 `{"mode": "isolated"}`과 영구 볼륨을 사용합니다. 캐시가 이미 준비되어 있으면 선택한 패키지를 재사용합니다. 경로 및 캐시 설정은 [스킬 배포](skill-publication.md)를 참고하세요.

Service는 추론 전에 리비전 매니페스트를 바탕으로 루트 대화의 카탈로그를 구성합니다. `environment_preparation: "warmup"`을 사용하면 모델 추론 중에 환경 인스턴스도 시작할 수 있습니다. 해당 환경에 의존하는 첫 작업은 연결을 열고 스킬 배포가 완료될 때까지 기다립니다. 패키지를 이미지에 미리 넣거나 캐시를 미리 채워 두면 처음 사용할 때의 비용을 줄일 수 있습니다.
