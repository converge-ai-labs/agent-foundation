---
title: 메모리
description: 대화가 끝나도 팀 지식을 장기 보존하고, Dreams 방식으로 지식을 자동 추출·정리하며, 게시 전에 변경 후보의 차이를 검토합니다.
---

여러 세션에 걸쳐 지식을 보존하려면 **Memory Space** 또는 [독립형 메모리](standalone-memory.md)를 사용합니다. Memory Space는 팀과 세션의 지식을 구조화된 Markdown으로 저장하고 자동으로 정리합니다. 독립형 메모리는 스레드에 마운트하는 파일 트리나 Mem0 시맨틱 레코드를 제공합니다.

| 목적                                                   | 사용 방식                                                       |
| ------------------------------------------------------ | --------------------------------------------------------------- |
| 팀 지식과 세션 메모를 공유하고 선별한 변경 사항을 검토 | [Memory Space](#memory-spaces)                                  |
| 특정 스레드에만 독립적인 버전 관리 파일 트리를 마운트  | [독립형 파일 메모리](standalone-memory.md#create-a-file-memory) |
| 의미적 유사도를 기준으로 짧은 사실 검색                | [Mem0 레코드 메모리](standalone-memory.md#record-memories)      |

## Memory Space

`POST /api/v1/memory-spaces`에 `{"name": "Engineering Guidelines"}`를 보내거나 Console에서 **Memories → Spaces → Create Space**를 선택해 Memory Space를 만듭니다. 각 Space는 파일을 `global/`과 `sessions/{session_id}/`로 나눠 관리합니다. `global/MEMORY.md`는 프롬프트 컨텍스트에 로드합니다.

에이전트 리비전이나 세션에 Space를 연결합니다.

```json
{
  "memory": {
    "enabled": true,
    "spaces": [{"name": "team_kb", "space_id": "mspace_abc123", "access": "write"}]
  }
}
```

여러 에이전트가 동시에 편집하면 낙관적 버전 검사를 적용합니다. `read_conflict`가 발생하면 에이전트는 `memory_file_view`로 파일을 다시 읽은 후 재시도합니다. 답변에 어떤 파일이 사용됐는지는 Console의 **Debug info** 또는 `TEXT_MESSAGE_END` 스트림 이벤트의 `memory_sources`에서 확인할 수 있습니다.

### 자동 정리 및 대화에서 지식 추출

Space에 **Organizer** 정책을 설정하거나 Console에서 **Organize now**를 클릭하면 메모의 중복을 제거하고 `global/MEMORY.md`를 갱신합니다.

```json
{
  "organization": {
    "enabled": true,
    "model": "model-gemini-pro",
    "check_interval_seconds": 60,
    "cooldown_seconds": 900,
    "trigger": {"type": "change_count", "count": 10}
  }
}
```

### 대화에서 지식 자동 추출하기

`POST /api/v1/memory-organizations`로 일회성 지식 정리 작업을 요청하거나 기존 대화 기록에서 지식을 추출할 수 있습니다(`session_ids`는 최대 100개). `"output": "candidate"`를 지정하면 변경 사항을 격리된 \*\*후보 트리(Candidate Tree)\*\*에 반영합니다. 관리자는 게시하기 전에 Console에서 변경 전후를 나란히 비교한 뒤 **Review candidate → Apply all changes**를 선택할 수 있습니다.

```json
{
  "target": {"kind": "space", "id": "mspace_abc123"},
  "model": "model-flagship-reasoning",
  "output": "candidate",
  "instructions": "Extract verified architecture decisions and production deployment policies.",
  "history": {
    "session_ids": ["ses_backend_refactor", "ses_auth_redesign"],
    "after": "2026-10-01T00:00:00Z",
    "max_runs": 50
  }
}
```

## 독립형 메모리

<span id="create-a-file-memory"></span> <span id="record-memories"></span> <span id="set-up-a-memory-provider"></span> <span id="create-a-record-memory"></span> <span id="read-and-edit-records"></span> <span id="recall"></span> <span id="mount-a-memory-on-a-thread"></span> <span id="what-agents-get"></span> <span id="files-and-history"></span> <span id="what-the-model-gets"></span>

- [독립형 파일 및 레코드 메모리](standalone-memory.md)
