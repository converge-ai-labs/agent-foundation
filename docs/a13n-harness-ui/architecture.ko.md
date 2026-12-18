---
title: '내부 구조: 앱 엔진, 하이브리드 스토리지, 협업'
sidebarTitle: 아키텍처 상세
description: Harness UI의 프로세스 로컬 HarnessUiApp 코어, YAML·SQLite·콘텐츠 주소 지정 기반의 5계층 스토리지, POSIX WAL 잠금 보호, CRDT 공유 초안을 살펴봅니다.
---

`a13n-harness-ui`는 하나의 로컬 엔진에서 터미널 인터페이스(TUI), 브라우저 WebUI, ACP 표준 입출력 어댑터, HTTP API, 관리 MCP, Bot, 코디네이터(Coordinator)를 동시에 구동합니다. 이 페이지에서는 PostgreSQL, Redis, 백그라운드 워커 데몬 없이 이를 구현하는 방식을 설명합니다. 일반적인 설정과 임베딩은 [설정 레퍼런스](configuration.md)와 [Python 앱 임베딩](embedding.md)을 참고합니다.

## 모든 인터페이스가 공유하는 `HarnessUiApp` 코어

모든 대화형 인터페이스와 자동화 인터페이스는 같은 프로세스 안에서 비동기 `HarnessUiApp` 인터페이스를 호출합니다.

```mermaid
flowchart TB
    subgraph Surfaces["Interactive & Programmatic Surfaces"]
        TUI["Terminal TUI"]
        WebUI["Browser WebUI (HTTP + WS)"]
        ACP["ACP (stdio)"]
        MgmtMCP["Management MCP (/api/automation/mcp)"]
        Bot["Bot & Connectors"]
    end

    App["HarnessUiApp (Process-local coordinator)"]

    subgraph Storage["Five-Tier Local Storage"]
        YAML["1. Desired YAML & Markdown<br/>(models/, agents/, mcp/, subagents/)"]
        Plugins["2. Data-root Content Plugins<br/>(Git-backed skill/agent bundles)"]
        SQLite["3. SQLite WAL Heads<br/>(threads, selections, drafts, inbox, OAuth)"]
        Objects["4. Immutable Content-Addressed Objects<br/>(generations, Run compositions, HarnessState)"]
        Memory["5. Process Memory<br/>(RootRunReceipt, active tasks, PTYs, presence)"]
    end

    Surfaces --> App
    App --> YAML & Plugins & SQLite & Objects & Memory

    class TUI,WebUI,ACP,MgmtMCP,Bot app
    class App a13n
    class YAML,Plugins,SQLite,Objects,Memory store
```

[Service](../a13n-service/architecture.md)와 달리 Harness UI는 분산 워커 리스, PID 조회, 프로세스 간 작업 인계를 사용하지 않습니다. 변경 가능한 헤드는 짧은 SQLite WAL 트랜잭션 안에서 예상 버전과 참조를 대조하는 낙관적 검사를 거칩니다. 활성 `RootRunReceipt` 핸들은 실제로 실행하는 프로세스에만 속합니다. 따라서 별도의 TUI와 WebUI 프로세스가 하나의 데이터 루트를 안전하게 공유할 수 있습니다.

## 5계층 하이브리드 스토리지와 세대 스냅샷

희망 상태를 담은 파일, 변경 가능한 포인터, 불변 스냅샷을 분리하면 로컬 작업 환경에서 흔한 두 가지 문제를 해결할 수 있습니다. 설정 파일을 편집해도 진행 중인 실행(Run)이 손상되지 않고, 실행이 실패하거나 취소되어도 마지막으로 정상적인 대화 상태가 유지됩니다.

| 계층 및 위치                               | 저장 내용                                                                                                                                               | 동시성 및 내구성 규칙                                                                                             |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| **1. 희망 설정 (`~/.a13n-harness-ui/`)**   | `a13n-harness-ui.yaml`, `models/`, `agents/`, `projects/`, `devices/`, `mcp/`, `subagents/*.md`                                                         | 검증에 통과한 설정을 불변 **승인 세대**로 만듭니다. YAML 편집 내용이 유효하지 않으면 이전 세대가 계속 사용됩니다. |
| **2. 콘텐츠 플러그인 (`<data>/plugins/`)** | 복제한 플러그인 트리 또는 로컬 플러그인 트리(`SKILL.md`, Markdown 서브에이전트, MCP 선언)                                                               | 사용자가 작성한 YAML은 그대로 두고 승인 세대에 인덱싱합니다.                                                      |
| **3. SQLite WAL (`<data>/metadata.db`)**   | 변경 가능한 스레드 메타데이터와 유지되는 설정 헤드, `last_execution`, `webui_draft`, `inbox_item`, `coordinator`, MCP OAuth 권한 부여 정보, Web Push 키 | 모델 호출, 도구 I/O, 스트리밍과 분리된 짧은 논블로킹 WAL 트랜잭션을 사용합니다.                                   |
| **4. 불변 객체 (`<data>/objects/`)**       | 정규화된 설정 세대, 실행별 **확정 구성**, 루트 및 하위 `HarnessState` 체크포인트                                                                        | 콘텐츠 주소를 사용하는 불변 객체입니다. 객체 바이트가 디스크에 기록된 후에만 SQLite 헤드를 원자적으로 갱신합니다. |
| **5. 인증 정보 및 메모리**                 | 권한 모드가 `0600`인 로컬 API 키, 공유 CLI 구독 저장소(`~/.codex`, `~/.copilot`), 활성 `RootRunReceipt`                                                 | 비밀 정보는 `HarnessState` 및 대화 기록과 분리된 인증 정보 파일과 실행별 메모리에 보관합니다.                     |

### POSIX SQLite WAL 권고 잠금 보호

POSIX 운영체제에서는 활성 SQLite 데이터베이스나 보조 파일(`-wal`, `-shm`, `-journal`)을 가리키는 파일 디스크립터를 열었다가 *닫으면* 읽기 전용으로 열었더라도 해당 프로세스의 `fcntl` 권고 잠금이 해제됩니다. 그러면 동시에 쓰는 프로세스가 사용 중인 보조 파일을 손상시키거나 연결을 해제할 수 있습니다. `HarnessUiApp`은 마이그레이션을 실행하기 전에 데이터베이스와 보조 파일의 정확한 경로(심볼릭 링크와 하드 링크 포함)를 프로세스 로컬의 네이티브 읽기 보호 장치에 등록합니다. Direct Local 파일 도구, 호스트 파일 미리 보기, 클립보드 및 첨부 파일 읽기, 스레드 분기 작업에서 이 장치를 확인합니다.

## 스레드에 유지되는 헤드와 불변 실행 구성

각 스레드는 변경 가능한 `thread_configuration` 헤드를 보유합니다. 여기에는 선택한 Agent, 기본 Model 재정의, 실행 환경 프로필, 기기 바인딩, MCP 서버가 포함됩니다. `submit_thread()`가 실행을 접수하면 다음과 같이 처리합니다.

1. 앱은 **승인된 설정 세대**를 기준으로 스레드의 현재 선택을 해석하고, 정확한 프롬프트, 모델 연결 경로, 기능, MCP 구성, 워크스페이스 루트를 담은 **불변 실행 구성** 객체를 저장합니다.
2. 모델 호출에 따른 효과가 발생하기 전에 `last_execution`에 접수된 실행 시도를 기록합니다.
3. 실행이 스트리밍되는 중에 `agents/*.yaml`을 편집하거나 `/model`로 모델을 전환해도 진행 중인 실행은 시작 시점에 저장한 구성으로 완료됩니다. 변경 사항은 다음 실행부터 적용됩니다.
4. 실행이 실패하거나 취소되면 `last_execution`에 최종 오류를 기록해 UI에서 확인할 수 있게 합니다. 스레드의 **선택된 재개 포인터**는 마지막으로 유효한 체크포인트를 계속 가리킵니다. 안전하게 내보낸 부분 상태가 있다면 여기에 포함됩니다.
5. 관찰된 파일 편집을 도구 반환 메타데이터에 첨부한 뒤 체크포인트에 저장합니다. `a13n.harness-ui.applied_edit`에는 정확한 `before` 및 `after` 스냅샷이 들어 있으므로, 워크스페이스가 나중에 변경되어도 diff 뷰어에서 당시의 편집 내용을 그대로 볼 수 있습니다.

SQLite 마이그레이션은 상위 버전 방향으로만 진행합니다. 덕분에 패키지 마이너 업그레이드 전후에 열려 있는 여러 TUI 및 WebUI 프로세스가 스키마 다운그레이드 잠금 없이 동일한 데이터베이스를 공유할 수 있습니다.

## 서브에이전트 세그먼트, 유지되는 셸 실행 감독, 실시간 동기화

- **위임된 하위 세그먼트:** 비동기 서브에이전트(`SubagentOperator`)는 독립된 하위 스레드로 실행되며 `execution_id`와 단조 증가하는 세그먼트 인덱스로 연결됩니다. `delegate`나 `resume_subagent`를 호출할 때마다 새로운 불변 세그먼트를 엽니다. 후속 세그먼트가 실패해도 UI에서 페이지를 넘겨 볼 수 있도록 마지막으로 완료된 최종 답변을 유지합니다.
- **코디네이터 구조:** Project에 연결된 스레드를 코디네이터로 승격하면 SQLite의 단일 원자적 쓰기 트랜잭션에서 `coordinator` 행(`auto_followup`)과 `coordinator_worker` 소유 관계를 추가합니다. 스레드 기록 테이블은 복제하지 않습니다.
- **재시작 후 유지된 셸 실행 복구:** `tools.execution.mode: auto` 또는 백그라운드 Shell이 장시간 실행되는 명령을 분리하면 SQLite에 고정된 실행 기록과 정확한 Envd 세션 및 프로세스 식별 정보를 저장합니다. 외부 `a13n-envd` 데몬과 세션이 살아 있는 동안 `HarnessUiApp`이 재시작하면 새 앱이 실행 중인 명령을 다시 감독하고, 명령을 재실행하지 않은 채 완료 결과를 수집합니다. 외부 데몬이 없는 인프로세스 Python 호출은 `lost`로 표시합니다.
- **경쟁 조건 없는 `watch_thread`와 CRDT 초안:** `app.watch_thread()`에 진입하면 SQLite 및 체크포인트 스냅샷을 읽기 **전에** 인메모리 구독자를 등록합니다. 이 순서 덕분에 최초 렌더링과 실시간 스트리밍 사이에 상태 전이 이벤트가 누락되지 않습니다. `LiveCursor`와 `SummaryCursor`는 프로세스 에포크를 포함해 서버가 재시작하면 데이터를 처음부터 다시 가져오도록 합니다. 브라우저 입력창의 초안은 `webui_draft`에 있는 크기 제한(`<= 512 KiB`)이 적용된 Yjs CRDT 행을 통해 별도로 동기화합니다. 사용자가 전송을 누르기 전까지 공동 편집 내용과 전송하지 않은 첨부 파일은 페이지를 새로고침해도 남아 있습니다.
