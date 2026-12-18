---
title: Environments
sidebarTitle: 개요
description: AI 에이전트를 위한 통합 실행 환경과 샌드박스입니다. 로컬 경로, 컨테이너, 클라우드 샌드박스에서 파일을 읽고 셸 명령을 실행하며 데스크톱을 자동화합니다.
---

**Environments**는 파일 시스템, OS 프로세스, 데스크톱 GUI 작업을 위한 이식 가능한 실행 인터페이스를 제공합니다. 애플리케이션이나 에이전트에서 로컬 디렉터리, Docker 컨테이너, 클라우드 microVM 중 어디에서 작업하든 같은 API를 사용합니다.

Environments는 `a13n-harness`에 포함되며, LLM 없이 독립적인 Python 라이브러리로도 사용할 수 있습니다.

## 시작하기

[Environments 빠른 시작](getting-started.md)에서 워크스페이스를 열고 파일을 쓰고 읽은 뒤 리소스를 정리해 보세요. 이후에는 작업에 맞는 가이드를 참고하세요.

| 작업                                     | 가이드                                                                  |
| :--------------------------------------- | :---------------------------------------------------------------------- |
| **실행 대상 선택**                       | [백엔드 선택](#choose-a-backend) (로컬, Docker, E2B, 클라우드 샌드박스) |
| **런타임 자격 증명과 옵션 설정**         | [프로바이더 구성](configuration.md)                                     |
| **명령 실행과 스트림 확인**              | [명령과 프로세스](commands.md)                                          |
| **파일 정보 확인, 검색, 읽기 범위 제한** | [작업](operations.md)                                                   |
| **대상 수명 주기 관리와 재연결**         | [수명 주기와 상태](lifecycle.md)                                        |
| **EIP로 기존 데몬에 연결**               | [원격 Envd](remote-envd.md)                                             |
| **에이전트에 실행 기능을 도구로 제공**   | [Harness 통합](../a13n-harness/environments.md)                         |

## 백엔드 선택

Environments는 두 가지 실행 경로를 제공합니다.

- **네이티브 실행:** 백엔드 자체의 파일 및 셸 API를 사용합니다 (`direct_local`, `docker`, `e2b`, `vercel`, `sprites`, `boxd`, `kosa8`).
- **Envd 실행:** 환경 상호작용 프로토콜(Environment Interaction Protocol, EIP)을 통해 `a13n-envd`에 연결합니다. OS 샌드박스, 아웃바운드 네트워크 제어, 데스크톱 Computer Use, 실시간 텔레메트리를 사용할 수 있습니다.

| 프로바이더       | 실행 유형       | 백엔드 동작                                                     |
| ---------------- | --------------- | --------------------------------------------------------------- |
| `direct_local`   | 네이티브        | 호스트 프로세스의 실행 계정으로 기존 로컬 경로에 접근합니다.    |
| `local_envd`     | Envd            | 호스트가 시작한 네이티브 `a13n-envd` 데몬에 stdio로 연결합니다. |
| `docker`         | 네이티브 / Envd | 관리되는 Docker 컨테이너에서 실행합니다.                        |
| `e2b`            | 네이티브 / Envd | 격리된 E2B 클라우드 샌드박스에서 실행합니다.                    |
| `daytona`        | Envd            | Daytona 클라우드 샌드박스에서 실행합니다.                       |
| `modal`          | Envd            | 서버리스 Modal 샌드박스에서 실행합니다.                         |
| `vercel`         | 네이티브 / Envd | Vercel Sandbox에서 실행합니다.                                  |
| `sprites`        | 네이티브 / Envd | Fly.io Sprite에서 실행합니다.                                   |
| `boxd`           | 네이티브        | 격리된 boxd VM에서 실행합니다.                                  |
| `kosa8`          | 네이티브        | kosa8 microVM 샌드박스에서 실행합니다.                          |
| `http_envd`      | Envd            | 기존 원격 Envd 데몬에 HTTP(S)로 연결합니다.                     |
| `websocket_envd` | Envd            | 역방향 WebSocket 터널을 통해 Envd 데몬에 연결합니다.            |

## 관리, 연결, 실행

```mermaid
flowchart TB
    Host["호스트: 대상 준비 (로컬 경로 / 컨테이너 / 클라우드 VM)"] --> Connector["EnvironmentConnector 생성"]
    Connector --> Exec["connector.open()으로 실행 열기"]
    Exec --> Ops["파일, 셸, 데스크톱 작업 수행"]
    Ops --> Close["실행 닫기"]
    Close --> Target["재사용할 수 있도록 대상 유지"]

    class Host app
    class Connector,Exec,Ops,Close a13n
    class Target store
```

1. **대상을 준비합니다.** 호스트가 디렉터리, 컨테이너, 클라우드 샌드박스 중 하나를 만들거나 등록된 디바이스를 선택합니다.
2. **커넥터를 만듭니다.** `EnvironmentConnector`는 네트워크 I/O 없이 고정된 대상을 기술합니다.
3. **실행을 엽니다.** `await connector.open()`은 활성 `EnvironmentExecution` 핸들을 반환합니다. 핸들을 닫으면 실행 리소스가 해제되고 대상은 유지됩니다.

## Harness와 함께 사용하기

`EnvironmentSource`를 제공하고 `HarnessBuilder`에 `DynamicEnvironmentCapability`를 추가합니다. 이 소스의 `ensure_ready()`는 `EnvironmentConnector`를 반환합니다 ([소스 제공](../a13n-harness/environments.md#supply-a-source) 참고). 필요한 경우 `EnvironmentMount`로 경로를 제한합니다.

```python
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=model,
    capabilities=(
        DynamicEnvironmentCapability(
            DynamicEnvironmentConfiguration(files_enabled=True, shell_enabled=True)
        ),
    ),
)
# Pass environment=source when calling await executable.run("...", environment=source)
```

## Local Envd 사용하기

로컬 워크로드에 네이티브 OS 격리, 아웃바운드 네트워크 제어, 데스크톱 Computer Use가 필요하면 호스트가 소유하는 `LocalEnvdProviderRuntime`을 만듭니다 ([프로바이더와 런타임](providers.md#local-envd-runtime) 참고).

```python
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)

runtime = LocalEnvdProviderRuntime(
    executable=resolve_a13n_envd_executable(),
    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(),
)
```

## 대상 유지와 상태 관리

대상을 생성하거나 시작한 뒤에는 프로바이더가 반환한 `EnvironmentState`를 호스트의 동시성 제어 아래 영속화합니다. 이후 실행에서는 저장한 상태를 바탕으로 커넥터를 다시 만들고, 세션이 끝나면 대상을 명시적으로 중지하거나 삭제합니다. 관리형 템플릿과 수명 주기 오케스트레이션은 [Service 실행 환경](../a13n-service/environments.md)을 참고하세요.
