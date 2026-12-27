---
title: 실행 환경과 프로젝트
description: 여러 저장소 루트를 프로젝트로 묶고, Full Control과 Envd OS 샌드박스를 전환하며, 원격 Envd 기기를 Harness UI에 연결합니다.
---

\*\*실행 환경(Environment)\*\*은 에이전트가 파일을 읽고 명령을 실행할 위치를 정합니다. \*\*프로젝트(Project)\*\*는 대화를 묶고 기본 작업 디렉터리와 설정을 제공합니다.

## 실행 환경 선택

프로젝트 디렉터리에서 원하는 실행 모드로 Harness UI를 시작합니다.

```console tab="Full Control"
a13n-harness-ui --environment-mode full-control
```

```console tab="Sandbox"
a13n-harness-ui --environment-mode sandbox
```

- 이후 턴에 적용할 모드를 바꾸려면 TUI의 `/environment` 또는 WebUI 입력창의 **Environments**를 사용합니다.
- 사용자 지정 프로필은 `--environment-profile <id>`로 선택합니다. 목록을 보려면 `a13n-harness-ui environment list --format json`을 실행합니다.

## 실행 권한

| 내장 프로필           | 런타임과 권한                                                         |
| --------------------- | --------------------------------------------------------------------- |
| `environment-native`  | 호스트 계정 권한으로 직접 실행(Envd 데몬 불필요)                      |
| `environment-envd`    | 로컬 Envd를 통한 Full Control(Computer Use 꺼짐)                      |
| `environment-desktop` | 로컬 Envd를 통한 Full Control(Computer Use 켜짐)                      |
| `environment-sandbox` | Envd OS 샌드박스의 파일 시스템 및 프로세스 워커(호스트 네트워크 상속) |

- **Full Control**은 터미널의 `PATH`, 내보낸 환경 변수, 계정 권한을 상속합니다. 일반 로컬 스레드에서 파일 도구와 셸의 초기 작업 디렉터리는 절대 경로와 `..`를 지원합니다. 프로젝트가 없어도 스레드 임시 디렉터리에서 계정 권한이 허용하는 경로로 접근할 수 있습니다. 명시적으로 읽을 때는 심볼릭 링크를 따라갑니다. 작업 디렉터리에서 시작하고 요청받은 범위 내에서 작업하세요. 셸을 비활성화하거나 셸 명령에 승인을 요구해도 파일 도구가 접근할 수 있는 경로는 줄어들지 않습니다. 파일 시스템 접근을 제한하려면 Sandbox를 선택하세요.
- **Sandbox**의 쓰기 범위는 프로젝트 루트와 스레드의 `tmp/`입니다. Linux와 macOS에서는 읽기도 제한합니다. Windows(실험적 MXC)는 쓰기를 제한하되 로컬 디스크의 읽기는 폭넓게 허용합니다. Sandbox가 실패하면 오류를 명시적으로 표시하며 Full Control로 자동 전환하지 않습니다. OS별 격리 범위는 [Envd 격리](../a13n-envd/isolation.md)를 확인합니다.

### 로컬 Envd 관리

**Settings → Environments → Local runtime**이나 CLI에서 Sandbox와 로컬 Computer Use에 필요한 관리형 Envd 바이너리를 설치, 시작, 확인 또는 중지할 수 있습니다.

```console
a13n-harness-ui environment status
a13n-harness-ui environment check --profile environment-envd
a13n-harness-ui environment configure --profile environment-envd
```

로컬 Computer Use를 활성화하려면 **Settings → Environments**에서 **Desktop capability**를 켜고 Harness UI를 다시 시작한 뒤, 호스트에서 **Check permissions**를 실행합니다.

## 프로젝트 파일 참조

여러 디렉터리를 포함하는 프로젝트를 만들거나 재사용할 기본값을 정하려면 루트 설정 옆에 `projects/work.yaml`을 저장합니다.

```yaml title="projects/work.yaml"
schema_version: "1"
kind: project
id: project-work
name: Work
position: 0
roots:
  - path: /absolute/path/to/code
  - path: /absolute/path/to/notes
```

`a13n-harness-ui config validate`로 검증합니다. 첫 번째 루트는 TUI를 시작하는 디렉터리이자 기본 작업 디렉터리입니다.

### 새 대화의 기본값

프로젝트 파일에 `defaults` 블록을 추가하거나 WebUI의 **Project settings**에서 편집합니다.

```yaml
defaults:
  agent: agent-reviewer
  environment_profile: environment-native
  harness_plugins: []
  environment_run_extensions: []
  mcp_servers: []
```

새 대화의 우선순위는 명시적인 실행 또는 UI 선택 → 프로젝트 기본값 → 에이전트 기본값 → 루트 YAML 기본값입니다. 기존 대화는 **Apply Project defaults**를 직접 클릭하기 전까지 저장된 설정을 유지합니다.

## Device 바인딩 추가

Envd로 다른 컴퓨터를 연결하면 에이전트가 원격 파일을 다루고 명령을 실행할 수 있습니다.

### Envd 연결 및 승인

1. 원격 컴퓨터에서 다음 명령을 실행합니다.

```console
a13n-envd connect https://your-webui-host.example.com --host work
```

2. 출력된 승인 URL을 WebUI에서 열어 확인 코드를 승인합니다.
3. **Project settings → Environments** 또는 **Conversation details → Configuration**에서 승인한 Device를 연결하고, 작업 디렉터리와 허용 작업을 지정합니다.

원격 작업 중에도 평소처럼 절전 모드로 전환하려면 명령에 `--keep-awake off`를 추가하세요. 참고: [원격 작업 중 자동 절전](../a13n-envd/configuration.md#idle-sleep-during-remote-work).

HTTP 또는 역방향 WebSocket으로 기기를 직접 정의하려면 `devices/*.yaml` 파일을 저장합니다. 여기에 토큰 원문 대신 자격 증명 참조를 사용합니다.

Device가 오프라인이 되어도 해당 기기의 선택적 스킬이나 컨텍스트 없이 채팅을 계속할 수 있습니다. 해당 기기의 파일이나 명령이 필요한 요청은 계속 그 기기로 전달됩니다. 다시 사용하려면 기기를 다시 연결하고 메시지를 보내세요.

설정을 변경하지 않고 같은 Device를 다시 시작했다면 해당 기기가 필요한 다음 턴에 새 세션이 열리고 채팅에 알림이 표시됩니다. 이전 명령은 자동으로 다시 실행되지 않습니다. 재시도하기 전에 원래 명령의 실행 결과를 확인하세요.

### Device 권한 취소

**Settings → Environments → Devices**를 열고 **Revoke**를 클릭하면 기기 자격 증명이 즉시 무효화됩니다. 권한 취소는 새 연결을 막습니다. 로컬 설정을 지우면 원격 파일에는 손대지 않고 저장된 항목만 제거합니다.

## 사용자 지정 실행 환경 프로필

클라우드 샌드박스 제공업체(Docker, E2B, Modal, Daytona, Vercel, Sprites)나 사용자 지정 Envd 이그레스 및 격리 정책을 연결하려면 `environment_profiles/*.yaml`에 `schema_version: "1"`, `kind: environment_profile`, `id`, `name`으로 프로필을 만듭니다. 제공업체별 예제는 [실행 환경 개요](../environments/index.md)를 참고합니다.
