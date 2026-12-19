---
title: 자동화와 문제 해결
description: CI 또는 셸 스크립트에서 에이전트 작업을 한 번 실행하고, 진단 로그 확인, 설치 업그레이드, 중단된 스레드 복구 방법을 알아봅니다.
---

CI나 스크립트에서 화면 없이 한 번 실행하는 작업에는 `a13n-harness-ui run`을 사용합니다. 중단된 작업을 다시 실행하기 전에 작업 상태와 저장된 체크포인트를 확인합니다.

## 자동화와 진단

[설정](setup.md)을 마쳤다면 대상 프로젝트 디렉터리에서 비대화형 작업을 실행합니다. 전역 플래그는 하위 명령 앞에 둡니다.

```console
# Print final text answer
a13n-harness-ui run "Review the current diff"

# Emit structured JSON operation receipt (exit 0 = completed, nonzero = failed/suspended)
a13n-harness-ui run "Review the current diff" --format json

# Continue a saved Thread or force Sandbox mode
a13n-harness-ui run "Summarize the next step" --resume thread-id --format json
a13n-harness-ui --environment-mode sandbox run "Inspect the repository"
```

일회 실행은 항상 무인 모드입니다. 외부 입력이나 사전 승인이 필요한 도구는 표시하지 않습니다. 셸 검토 등 인수에 따라 달라지는 검사는 그대로 적용됩니다. 승인이 필요한 호출은 실행 전체를 일시 중지하지 않고 실패합니다. `run --resume`은 스레드에 저장된 프로젝트와 루트를 유지합니다. 저장된 결정 요청 때문에 실행을 시작할 수 없다면 대화형 터미널에서 `a13n-harness-ui --resume thread-id`로 열어 응답합니다.

| 증상                               | 해결 방법                                                                                                           |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| 설정 변경이 반영되지 않음          | `a13n-harness-ui config validate`와 `config show`를 실행합니다. 변경 내용이 유효하지 않으면 기존 설정이 유지됩니다. |
| 에이전트를 시작할 수 없음          | 모델 ID, 기능 키, 목록 ID, 사용자 지정 서브에이전트와 내장 서브에이전트의 이름 중복을 확인합니다.                   |
| Sandbox 준비 검사 실패             | `a13n-harness-ui doctor`를 실행하고 표시된 요구 사항을 해결합니다.                                                  |
| 제출 거부 또는 초안이 닫힘         | `/recover`로 버퍼의 입력을 되살리고 표시된 문제를 해결한 뒤 다시 제출합니다.                                        |
| `[System] Retrying model request…` | 제공업체 연결이 일시적으로 중단되었습니다. 완료된 도구를 다시 실행하지 않고 턴당 최대 5번 시도합니다.               |
| 소스 체크아웃에서 가져오기 오류    | Git 브랜치를 전환한 후 `make sync` 또는 `make a13n-harness-ui`를 실행합니다.                                        |

편집기나 외부 프로그램에서 세션을 제어하려면 [ACP](agent-client-protocol.md)를 사용합니다.

OTLP 텔레메트리는 [추적](observation.md), 서버 재시작 후 복구는 [WebUI](webui.md), 전체 CLI 구문은 [명령 참조](command-reference.md)를 확인합니다.

## 로그, 업데이트, 종료

### 진단 보고서와 체크포인트 복구

1. **로그 및 충돌 보고서:** 예기치 않은 오류가 발생하면 시스템 임시 디렉터리에 `a13n-harness-ui-error-*.json`을 기록합니다. 자동으로 업로드하지 않으며, 공유 전에 내용을 확인합니다. 대화형 로그는 `<data-root>/logs/terminal.log`에서 순환하며, 5 MiB 단위로 백업 3개를 유지합니다. 실행 ID로 관련 항목을 찾을 수 있습니다.
2. **종료 또는 충돌 후 재개:** 출력된 `a13n-harness-ui --resume <thread-id>` 명령으로 스레드를 다시 열고 `/status`와 `/history`를 확인합니다. 완료된 도구 결과는 보존됩니다. 응답이 없는 호출 가운데 재시도 가능한 호출에는 새 권한 검사와 함께 [`tool_recovery="declared"`](../a13n-harness/state-and-resume.md#resume-unanswered-tool-calls) 정책을 적용합니다.

### Harness UI와 Envd 런타임 업데이트

`uv tool`로 설치한 버전을 업그레이드하기 전에는 실행 중인 TUI/WebUI 세션을 닫습니다.

```console
a13n-harness-ui update
```

Linux의 ZFS에 있는 도구 디렉터리를 업그레이드하는 도중 uv가 `Failed to clone`을 표시하면 복사 모드를 사용합니다. `UV_LINK_MODE`에 비어 있지 않은 값을 지정하지 않았다면 `a13n-harness-ui update`가 이 모드를 자동으로 선택합니다. 스크립트나 이전 버전에서 오류가 계속되면 복사 모드로 uv를 직접 실행합니다.

```bash
UV_LINK_MODE=copy uv tool upgrade a13n-harness-ui
```

WebUI의 **Settings → Diagnostics → About**에서 설치 버전, 사용 가능한 릴리스, 해당 버전에 적용되는 보안 권고를 확인합니다. 터미널에서는 시스템 알림에 사용 가능한 릴리스가 표시됩니다. 설치할 때 사용한 패키지 관리자로 Harness UI를 업데이트합니다.

한 번의 실행에서만 알림 확인을 건너뛰려면 `webui` 하위 명령 앞이나 터미널 시작 명령에 `--no-update-check`를 지정합니다. 두 인터페이스에서 모두 확인을 끄려면 `a13n-harness-ui.yaml`에 다음과 같이 설정합니다.

```yaml title="a13n-harness-ui.yaml"
process:
  update_check: false
```

터미널 알림만 끄려면 `process.terminal_update_check: false`를 사용합니다.

Sandbox 모드에 맞는 `a13n-envd` 바이너리를 확인하거나 내려받을 때, 또는 독립 실행형 데몬을 업그레이드할 때는 같은 데이터 루트를 사용하는 인스턴스를 먼저 종료합니다.

```console
a13n-harness-ui envd update --check
a13n-harness-ui envd update
a13n-harness-ui envd update --executable /absolute/path/to/a13n-envd
```

macOS에서 바이너리를 교체한 뒤 화면 기록 또는 손쉬운 사용 권한을 다시 부여해야 한다면 [macOS 권한 복원](../a13n-envd/computer-use.md#restore-macos-permissions-after-an-upgrade)을 따릅니다.
