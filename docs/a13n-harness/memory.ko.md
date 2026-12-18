---
title: 메모리
description: 버전 관리되는 파일 메모리나 의미 기반 Mem0 레코드 저장소를 Harness 에이전트에 연결해 지식과 사용자 선호를 여러 스레드에 걸쳐 유지합니다.
---

한 스레드에서 얻은 지식을 이후 스레드에서도 활용하려면 **메모리**를 사용합니다. 한 스레드 안에서 작업과 메모를 관리할 때는 [작업 상태](context.md#working-state)를 사용합니다.

| 메모리 유형   | 기능                     | 모델이 읽고 쓰는 방식                                                                    |
| ------------- | ------------------------ | ---------------------------------------------------------------------------------------- |
| 파일 메모리   | `FileMemoryCapability`   | UTF-8 Markdown 파일 트리(`DirectoryFileStore`)를 읽고, 편집할 때 파일 버전을 확인합니다. |
| 레코드 메모리 | `RecordMemoryCapability` | 저장한 짧은 사실(`MEM0_OSS` / `MEM0_PLATFORM`)을 의미 유사도로 검색합니다.               |

## 파일 메모리

`DirectoryFileStore`와 `FileMount`로 영속 디렉터리를 마운트합니다. 각 스레드의 `MemoryCursors` 스냅샷을 `HarnessState`와 함께 저장하면 변경되지 않은 파일을 턴마다 다시 보내지 않아도 됩니다.

```python title="memory_demo.py"
import asyncio
from tempfile import TemporaryDirectory
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import FileMemoryCapability, FileMemoryLimits, FileMount, MemoryCursors
from a13n_harness.providers.memory import DirectoryFileStore


async def main() -> None:
    with TemporaryDirectory() as directory:
        store = DirectoryFileStore(directory)
        cursors = MemoryCursors()
        memory = FileMemoryCapability(
            [FileMount("user", store, "write", always_load=("preferences.md",))],
            limits=FileMemoryLimits(context_bytes=16_384, always_load_bytes=4_096),
            cursors=cursors,
        )
        executable = HarnessBuilder().build(
            AgentSpec(model="openai-responses:gpt-5"),
            output_type=str,
            capabilities=(memory,),
        )
        result = await executable.run("Remember that I prefer concise Chinese replies.")
        print(result.output_or_raise())
        # Persist result.state.model_dump_json() and cursors.snapshot() together.
```

### 모델에 제공되는 정보와 도구

각 `FileMount`는 `<memory-context>` 색인과 `always_load` 파일을 모델 컨텍스트에 넣고 `memory_file_*` 도구를 제공합니다. `read` 마운트에서는 `view`와 `grep`만 사용할 수 있습니다.

| 도구                 | 동작                                                                            |
| -------------------- | ------------------------------------------------------------------------------- |
| `memory_file_view`   | 디렉터리 목록을 조회하거나, 파일을 읽고 읽은 버전을 기록합니다.                 |
| `memory_file_grep`   | 여러 파일에서 줄 단위로 검색합니다. `regex=True`로 정규식을 사용할 수 있습니다. |
| `memory_file_create` | 새 파일을 만듭니다. YAML 프런트매터에 `description`을 넣을 수 있습니다.         |
| `memory_file_edit`   | 읽은 버전을 확인한 뒤 `old_string`을 `new_string`으로 바꿉니다.                 |
| `memory_file_append` | 기존 파일 끝에 텍스트를 추가합니다.                                             |
| `memory_file_move`   | 파일 이름을 바꾸거나 파일을 이동합니다.                                         |
| `memory_file_delete` | 파일을 읽을 때 기록한 버전을 기준으로 삭제합니다.                               |

파일을 읽은 뒤 다른 스레드에서 해당 파일을 변경하면 쓰기 작업은 `read_conflict`를 반환합니다. 모델은 최신 파일을 다시 읽은 뒤 재시도합니다. 자체 데이터베이스를 파일 메모리의 백엔드로 쓰려면 `a13n_harness.providers.memory`의 `FileStore`를 구현합니다.

## 레코드 메모리

Mem0 OSS 또는 Mem0 Platform 저장소를 테넌트나 사용자별 `namespace`에 연결하고 `RecordMemoryCapability`를 추가합니다.

```python
import httpx2
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import RecordMemoryCapability, RecordMemoryLimits, RecordMount
from a13n_harness.providers.memory import MEM0_OSS  # or MEM0_PLATFORM

async with (
    httpx2.AsyncClient(timeout=30) as http,
    MEM0_OSS.open({"base_url": "http://localhost:8888"}, namespace="alice", http=http) as store,
):
    memory = RecordMemoryCapability(
        [RecordMount("facts", store, "write")],
        limits=RecordMemoryLimits(record_chars=8000, recall_limit=5, recall_bytes=8192),
    )
    executable = HarnessBuilder().build(
        AgentSpec(model="openai-responses:gpt-5"), output_type=str, capabilities=(memory,)
    )
    await executable.run("Remember that I drink green tea.")
```

실행을 시작하면 `<memory-recall>`로 의미상 가장 가까운 레코드가 모델 컨텍스트에 들어갑니다. 자동 검색을 끄려면 `recall=False`를 설정합니다. 모델은 `memory_record_search`, `memory_record_list`, `memory_record_add`, `memory_record_update`, `memory_record_delete`를 사용해 레코드를 조회하거나 변경합니다. `read` 마운트에서는 검색과 목록 조회만 가능합니다. 커스텀 벡터 또는 검색 백엔드를 연결하려면 `RecordStore`를 구현합니다.
