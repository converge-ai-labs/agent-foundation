---
title: 데몬 구성과 전송 방식
sidebarTitle: 구성과 전송 방식
description: Envd의 stdio, HTTP, 역방향 WebSocket 전송 방식과 세션 기본값, 명령 실행, 시스템 텔레메트리 수집을 구성합니다.
---

`a13n-envd`를 시작할 때 호스트에 연결하는 방식, 허용할 명령, 실행에 사용할 OS 계정을 설정합니다. 샌드박스 설정을 포함한 사전 빌드 컨테이너 이미지는 [샌드박스 이미지](sandbox.md)를 참조하세요.

## Service에 연결

`write` 권한이 있는 API 토큰을 권한이 `0600`인 파일에 저장한 뒤 컴퓨터를 Service 워크스페이스에 등록합니다.

```sh
a13n-envd connect-service https://control.example.com --host work \
  --workspace-id ws_example --api-token-file /private/path/api-token \
  --default-working-directory /path/to/project
```

처음 실행하면 컴퓨터를 등록하고 전용 디바이스 자격 증명을 `--state-dir`(기본값 `~/.a13n-envd`) 아래에 저장합니다. 이후에는 API 토큰 파일 없이 `a13n-envd connect-service work`로 다시 시작할 수 있습니다.

저장한 자격 증명을 잃어버렸다면 `If-Match`를 포함해 `POST /api/v1/client-environments/{id}/rotate-credential?workspace_id=…`를 호출하여 교체합니다. 새 토큰을 비공개 파일에 저장하고 `--credential-file /private/path/device-token`을 지정해 다시 시작합니다.

## Harness UI에 연결

Harness UI 서버에 아웃바운드 연결을 시작합니다.

```console
a13n-envd connect https://host.example.com --host work
```

1. 출력된 승인 URL을 열고 로그인한 뒤 일치하는 확인 코드를 승인합니다.
2. Envd를 계속 실행합니다. 이후 다시 시작할 때는 `a13n-envd connect work`를 실행합니다.

루프백(`http://127.0.0.1:8765`)을 제외하면 HTTPS가 필요합니다. 사설 CA에는 `--ca-file`, 표시 이름에는 `--name`, 기본 경로에는 `--default-working-directory`를 사용합니다.

### 저장된 인스턴스와 호스트

Envd는 디바이스 ID와 호스트별 자격 증명을 `--state-dir`에 저장합니다. 환경 변수는 `A13N_ENVD_STATE_DIR`이고, 기본값은 Unix의 `~/.a13n-envd` 또는 Windows의 `%LOCALAPPDATA%/.a13n-envd`입니다.

컴퓨터 한 대를 서로 다른 호스트 두 곳에 연결하려면 프로세스를 따로 실행하고 각각의 `--instance`와 `--host`를 지정합니다.

```console
a13n-envd connect https://personal.example.com --instance personal --host personal
a13n-envd connect https://team.example.com --instance team --host team
```

재시작 후에도 상태 디렉터리를 유지하고 계정 자격 증명과 동일하게 보호합니다.

## 명령 실행 활성화

기본적으로 Envd는 파일 작업만 허용합니다. 실행 계정으로 `/bin/sh`(Unix) 또는 PowerShell(Windows)을 사용하려면 Full Control을 활성화합니다.

```bash
A13N_ENVD_FULL_CONTROL=1 a13n-envd connect https://host.example.com
```

허용할 명령을 직접 지정하려면 데몬 JSON에서 `full_control`을 생략하고 `trusted_executable_roots`와 `shell_profiles`를 명시합니다.

```json
{
  "default_working_directory": "/absolute/path/to/workspace",
  "trusted_executable_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
  "shell_profiles": [
    {
      "profile_id": "sh",
      "display_name": "POSIX shell",
      "native_executable": "/bin/sh",
      "fixed_arguments": ["-c"],
      "executable_search_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
      "max_script_bytes": 1048576
    }
  ]
}
```

## 구성 우선순위

<span id="minimal-standalone-configuration"></span>

Envd는 아래 다섯 계층을 우선순위가 낮은 것부터 합칩니다. 객체는 재귀적으로 병합하고 스칼라와 배열은 앞선 값을 대체합니다.

1. 내장 기본값
2. `--config /path/to/a13n-envd.json`
3. `A13N_ENVD_CONFIG_JSON`
4. 스칼라 `A13N_ENVD_*` 환경 변수(예: `A13N_ENVD_FULL_CONTROL=true`, `A13N_ENVD_DEVICE_ID=...`, `A13N_ENVD_ALLOW_SUDO=false`)
5. 명시적으로 지정한 CLI 플래그

## 전송 프로필

배포 방식에 맞춰 `A13N_ENVD_TRANSPORT`를 설정합니다.

| 프로필              | 연결 방향                     | 주요 용도                                      |
| ------------------- | ----------------------------- | ---------------------------------------------- |
| `stdio`             | 부모 프로세스의 파이프        | 호스트가 관리하는 로컬 데몬(기본값)            |
| `http`              | 호스트에서 Envd에 연결        | 직접 연결하는 HTTPS 데몬 또는 루프백 HTTP 데몬 |
| `reverse_websocket` | Envd에서 호스트에 연결(`wss`) | NAT나 방화벽 뒤에서 시작하는 아웃바운드 연결   |

다음 예시는 루프백 HTTP로 실행합니다.

```bash
mkdir -p "$HOME/.a13n-envd-runtime" && chmod 700 "$HOME/.a13n-envd-runtime"
export A13N_ENVD_RUNTIME_DIR="$HOME/.a13n-envd-runtime"
export A13N_ENVD_DEVICE_ID=device-http-example
export A13N_ENVD_TRANSPORT=http
export A13N_ENVD_HTTP_BIND=127.0.0.1:8787
export A13N_ENVD_HTTP_CREDENTIAL_FILE=/private/envd-token
export A13N_ENVD_HTTP_PLAINTEXT_SCOPE=loopback
a13n-envd --default-working-directory /absolute/path/to/workspace
```

HTTPS를 사용하려면 `A13N_ENVD_HTTP_PLAINTEXT_SCOPE`를 해제하고 `A13N_ENVD_HTTP_TLS_CERT_FILE`과 `A13N_ENVD_HTTP_TLS_KEY_FILE`을 설정합니다. `reverse_websocket`에는 `A13N_ENVD_REVERSE_WS_URL`과 `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE`을 설정합니다.

## 데몬 수명과 재시작

<span id="lifecycle-and-ownership"></span>

| 배포 방식                                         | 명령                            | 재시작 주체                         |
| ------------------------------------------------- | ------------------------------- | ----------------------------------- |
| 외부 서비스 관리자 또는 호스트가 관리하는 `stdio` | `a13n-envd daemon [options]`    | 서비스 관리자 또는 호스트           |
| 독립 실행형 HTTP 또는 역방향 WebSocket            | `a13n-envd supervise [options]` | 내장 감독 프로세스(최대 3회 재시작) |

재시작해도 디바이스 ID, 워크스페이스 파일, 자격 증명은 유지됩니다. 데몬은 새 세대로 시작하므로 클라이언트가 새 세션을 열어야 합니다.

### 원격 작업 중 자동 절전

`connect`와 `connect-service`는 기본적으로 `--keep-awake active`를 사용합니다. Envd는 모든 작업이 끝나고 마지막 작업 요청 후 5분이 지날 때까지 유휴 상태로 인한 절전 모드 전환을 막도록 OS에 요청합니다. 유휴 연결이나 연결 유지 신호는 이 시간을 연장하지 않습니다. 장시간 실행되는 작업이나 연결된 화면 스트림은 화면이 바뀌지 않아도 배터리를 소모할 수 있습니다.

기존 절전 설정을 유지하려면 `a13n-envd connect work --keep-awake off`를 실행하세요. 독립 실행형 데몬의 기본값은 `off`입니다. `--keep-awake active`로 켜거나 환경 변수 `A13N_ENVD_KEEP_AWAKE` 또는 JSON 필드 `keep_awake`로 설정할 수 있습니다.

화면은 계속 꺼지거나 잠길 수 있으며 잠금 상태에서는 데스크톱 제어가 제한될 수 있습니다. 수동 절전, 덮개 닫기, 배터리 부족 또는 OS 정책으로 컴퓨터가 절전 모드로 전환될 수 있습니다. Linux에서는 GNOME, KDE 또는 systemd-logind의 지원이 필요합니다. Linux 관리형 브로커에서는 OS가 전원을 관리합니다.

## 기동 계정과 sudo

Linux에서 Envd는 기본적으로 데몬을 시작한 사용자로 실행됩니다. root에서 미리 준비한 비root 계정으로 전환하려면 `execution.uid`와 `execution.gid`(또는 `A13N_ENVD_EXECUTION_UID`와 `A13N_ENVD_EXECUTION_GID`)를 둘 다 설정합니다.

> [!IMPORTANT]
> `execution.allow_sudo`의 기본값은 `true`이며 이미지의 sudoers 설정을 따릅니다. Linux에서 `no_new_privs`로 권한 상승을 차단하려면 `--allow-sudo false` 또는 `A13N_ENVD_ALLOW_SUDO=false`를 지정합니다.

## 상태 프로브와 모니터링

### 선택적 상태 프로브

인증이 필요 없는 HTTP 생존 프로브를 활성화할 수 있습니다. `GET /healthz` 또는 `/ping`은 `200 ok`를 반환합니다.

```bash
A13N_ENVD_HEALTH_ENABLED=true A13N_ENVD_HEALTH_BIND=127.0.0.1:8080 a13n-envd daemon
```

### 시스템 정보와 리소스 모니터링

Envd는 호스트 또는 컨테이너의 CPU, 메모리, 디스크 지표를 표본 수집하고 Prometheus 또는 OpenTelemetry를 통해 내보낼 수 있습니다. 설정 방법은 [모니터링과 지표](monitoring.md)를 참조하세요.

## 독립 실행형 데몬 설정 항목

| JSON 필드                                    | 기본값 및 용도                                                                                    |
| -------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| `device_id`                                  | 고정된 디바이스 ID(기본값은 설치 상태 디렉터리 기준)                                              |
| `default_working_directory`                  | 세션의 초기 작업 디렉터리(기본값은 데몬을 시작한 디렉터리)                                        |
| `directory_discovery`                        | `true` — 세션을 열기 전에 제한된 범위에서 디렉터리 탐색 허용                                      |
| `keep_awake`                                 | `off` / `active`                                                                                  |
| `idle_timeout_ms` / `max_lifetime_ms`        | 세션의 기본 유휴 제한 시간(`3600000`ms)과 최대 수명                                               |
| `vm_startup_timeout_ms`                      | `120000`ms — VM이 기동을 마치고 세션을 받아들일 때까지 허용하는 시간                              |
| `execution.uid`, `execution.gid`             | 선택 설정으로, Linux UID와 GID를 쌍으로 지정                                                      |
| `execution.allow_sudo`                       | `true` — Linux에서 `false`로 설정하면 `no_new_privs` 적용                                         |
| `sandbox`                                    | `{"mode":"disabled"}`, Linux `filesystem` 또는 디렉터리 `grants`를 지정한 `restricted`            |
| `egress`                                     | `{"mode":"inherit"}`, `deny` 또는 `controlled`([세션의 아웃바운드 네트워크 제어](egress.md) 참조) |
| `full_control`                               | `false` — 활성화하면 네이티브 셸을 사용하고 환경을 상속                                           |
| `computer_use`                               | `false` — 활성화하면 데스크톱 제어 허용([Computer Use](computer-use.md) 참조)                     |
| `trusted_executable_roots`, `shell_profiles` | `full_control`이 `false`일 때 적용할 명시적 명령 허용 목록                                        |
| `limits`                                     | 디바이스 및 세션별 동시 실행 수, 파일 크기, 스풀 크기의 상한                                      |
