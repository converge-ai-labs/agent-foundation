---
title: 독립형 메모리 레퍼런스
description: 버전 관리형 독립 파일 메모리와 Mem0 시맨틱 레코드 메모리를 만들고, Service 스레드에 직접 마운트하며 리비전 이력을 관리합니다.
---

공유 [Memory Space](memory.md)가 필요 없다면 독립형 **파일 메모리**(리비전 이력을 제공하는 PostgreSQL 기반 Markdown 트리) 또는 **레코드 메모리**(Mem0 시맨틱 벡터 저장소)를 스레드에 직접 마운트합니다.

## 파일 메모리 만들기

PostgreSQL 기반 파일 저장소를 만듭니다. `write` 권한이 필요하며, `guidance.system_preset`에는 `"general"` 또는 `"journal"`을 지정할 수 있습니다.

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "Team conventions", "type": "postgres",
       "guidance": {"system_preset": "general", "custom": "Record decisions with their reason.", "timezone": "UTC"},
       "always_load": ["README.md"]}'
```

메타데이터나 `always_load`를 변경하려면 `If-Match`를 포함해 `PATCH /api/v1/memories/{id}`를 호출합니다. 메모리를 삭제하려면 `DELETE /api/v1/memories/{id}`를 호출합니다.

### 파일과 변경 이력

버전이 관리되는 파일을 조회, 편집 또는 복원합니다. 용량 제한은 파일당 64 KiB, 메모리당 32 MiB입니다.

| 엔드포인트                                            | 작업                                                                         |
| ----------------------------------------------------- | ---------------------------------------------------------------------------- |
| `GET /api/v1/memories/{id}/files?prefix=` / `/{path}` | 디렉터리 경로 목록을 조회하거나 파일 내용과 ETag를 읽습니다.                 |
| `POST /api/v1/memories/{id}/files`                    | `{path, content}`로 파일을 만듭니다.                                         |
| `PUT` / `DELETE /api/v1/memories/{id}/files/{path}`   | 해당 파일의 `If-Match`를 사용해 파일을 변경하거나 삭제합니다.                |
| `POST /api/v1/memories/{id}/files/move`               | 원본 파일의 `If-Match`를 사용해 `{source, destination}`으로 이름을 바꿉니다. |
| `GET /api/v1/memories/{id}/revisions` / `/{seq}`      | 변경 이력과 diff의 변경 구간을 확인합니다.                                   |
| `POST /api/v1/memories/{id}/revisions/{seq}/restore`  | 이전 리비전을 새 커밋으로 복원합니다.                                        |

## 레코드 메모리

1. **메모리 공급자 만들기:** `POST /api/v1/memory-providers`로 `mem0_platform`(`https://api.mem0.ai`) 또는 셀프 호스팅 `mem0_oss`(`config.base_url`)를 등록한 뒤, `POST /api/v1/memory-providers/{provider_id}/test`로 확인합니다.
2. **레코드 메모리 만들기:**

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "User facts", "type": "mem0_platform", "provider_id": "memprov_...",
       "guide": "Record one stable fact about the user per record."}'
```

### 레코드 읽기 및 편집

실행이 시작되면 `recall`(기본값 `true`)이 가장 잘 일치하는 레코드를 컨텍스트에 추가합니다. 개수는 `memory.recall_limit`(기본값 5)으로 지정합니다. `/api/v1/memories/{id}/records`에서 `GET`(페이지 단위 조회), `POST .../search`(`{query}`), `POST`(`{text}`), `PUT .../{record_id}`(`{text}`), `DELETE .../{record_id}`로 레코드를 직접 관리합니다.

## 스레드에 메모리 마운트하기

**스레드의** `If-Match`를 사용해 스레드당 독립형 메모리를 최대 8개 연결할 수 있습니다. 에이전트 전체의 기본값은 `agent.config.memory_mounts`에서 설정합니다.

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d '{"name": "team", "memory_id": "mem_...", "access": "write"}'
```

`memory` [도구 모음](tools.md#built-in-toolsets)을 활성화하면 파일 마운트는 `memory_file_*`([파일 도구](../a13n-harness/memory.md#what-the-model-gets)), 레코드 마운트는 `memory_record_*` 도구를 제공합니다. `read` 마운트는 읽기·검색 도구만 제공합니다.
