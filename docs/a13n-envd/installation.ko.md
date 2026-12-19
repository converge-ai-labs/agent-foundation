---
title: Envd 설치
sidebarTitle: 설치
description: 검증된 a13n-envd 릴리스 바이너리를 내려받고 standard, slim, desktop, VM 변형을 선택하거나 Cargo로 소스를 빌드합니다.
---

파일, 명령 또는 데스크톱 작업을 수행할 컴퓨터에 `a13n-envd`를 설치합니다. Harness UI는 로컬 Sandbox 모드에 맞는 바이너리를 자동으로 내려받습니다. 컴퓨터를 원격 디바이스로 등록하거나 `a13n-envd`를 직접 관리하려면 이 가이드를 따르세요.

## 바이너리 변형 선택

Linux, macOS, Windows의 릴리스 대상 6개는 모두 `slim`과 `default` 빌드를 배포합니다. Linux에는 `vm`도 있습니다. 모든 변형은 동일한 EIP 스키마를 사용합니다. 설치된 바이너리의 변형은 `a13n-envd --build-variant`로 확인할 수 있습니다.

| 변형        | 포함 기능                                                                                                                  | 압축 파일 접미사 |
| ----------- | -------------------------------------------------------------------------------------------------------------------------- | ---------------- |
| `slim`      | 파일, 셸 및 프로세스, 전송, 네이티브 격리와 아웃바운드 네트워크 제어, 전송 방식과 TLS, 모니터링과 내보내기, 등록, 업데이트 | `-slim`          |
| `default`   | `slim`의 기능과 네이티브 데스크톱 스크린샷, 입력, 클립보드, 접근성                                                         | 없음             |
| `vm`(Linux) | `default`의 기능과 내장 microVM 백엔드                                                                                     | `-vm`            |

설치 프로그램의 기본값은 `default`입니다. 헤드리스 서버에는 `--variant slim`(`A13N_ENVD_VARIANT=slim`), Linux에서 microVM 격리를 사용하려면 `--variant vm`(`A13N_ENVD_VARIANT=vm`)을 지정합니다.

## 버전이 일치하는 바이너리 빌드

소스에서 개발할 때는 버전이 일치하도록 `a13n-envd-client`와 같은 체크아웃에서 `a13n-envd`를 빌드합니다.

```bash
cargo build --locked --package a13n-envd
export A13N_ENVD_EXECUTABLE="$PWD/target/debug/a13n-envd"
```

`slim` 빌드에는 `--no-default-features`를 사용합니다. Linux에서 `vm`을 빌드하려면 C 컴파일러와 `protoc >= 3.12`를 준비하고 `BOXLITE_DEPS_STUB=2 BOXLITE_EMBED_RUNTIME=1 cargo build --locked --package a13n-envd --features vm`을 실행합니다.

## Console에서 이 컴퓨터 연결

**Console → Environments → Instances → Connect my computer**에서 워크스테이션을 Service 워크스페이스에 등록합니다.

- **macOS 런처 앱(소스 체크아웃):** 위에서 설명한 바이너리를 빌드하고 `make envd-app-install`(업그레이드할 때는 `ENVD_APP_ARGS=--replace` 지정)을 실행해 `~/Applications/A13N Envd.app`을 설치합니다. **Connect my computer**를 클릭하고 앱에서 작업 디렉터리와 데스크톱 접근 허용 여부를 선택한 뒤, 6자리 페어링 코드를 Console에 입력합니다. 데스크톱을 제어하려면 macOS 화면 기록 및 손쉬운 사용 권한을 부여해야 합니다.
- **터미널 페어링(Linux, Windows 또는 런처가 없는 macOS):** Console에서 **Connect from a terminal**을 선택하고 복사한 `a13n-envd connect-service --pairing-id ...` 명령을 10분 안에 실행합니다. `A13N_ENVD_FULL_CONTROL=1`을 설정하면 셸을 제한 없이 사용하고, `--computer-use true`를 지정하면 데스크톱을 제어할 수 있습니다. 저장한 프로필은 언제든 `a13n-envd connect-service <saved-host-name>`으로 다시 연결할 수 있습니다.

## 배포된 바이너리 설치

네이티브 `a13n-envd`의 버전을 설치한 Python 패키지 [`a13n-envd-client`](python-client.md#install)에 맞춥니다. `1.2.3rc1`은 `1.2.3-rc.1`에 해당합니다. 두 설치 프로그램 모두 `SHA256SUMS`를 검증한 뒤 원자적으로 압축을 풉니다.

### Linux 및 macOS

```bash
curl -fsSLo install-a13n-envd.sh \
  https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.sh
ENVD_VERSION="$(python -c 'from importlib.metadata import version; import re; print(re.sub(r"rc([0-9]+)$", r"-rc.\1", version("a13n-envd-client")))')"
sh install-a13n-envd.sh --version "$ENVD_VERSION" --install-dir "$HOME/.local/bin"
"$HOME/.local/bin/a13n-envd" --version
```

### Windows(PowerShell)

```powershell
Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.ps1' -OutFile install-a13n-envd.ps1
$envdVersion = python -c "from importlib.metadata import version; import re; print(re.sub(r'rc([0-9]+)$', r'-rc.\1', version('a13n-envd-client')))"
& .\install-a13n-envd.ps1 --version $envdVersion --install-dir "$env:LOCALAPPDATA\A13N\bin"
& "$env:LOCALAPPDATA\A13N\bin\a13n-envd.exe" --version
```

| 설치 프로그램 플래그                 | 환경 변수                       | 동작                                                                                                 |
| ------------------------------------ | ------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `--version X.Y.Z`                    | `A13N_ENVD_VERSION`             | 정확한 네이티브 버전. 생략하면 배포 채널이 가리키는 최신 안정 버전을 설치합니다.                     |
| `--install-dir PATH`                 | `A13N_ENVD_INSTALL_DIR`         | 설치 디렉터리(`~/.local/bin`, root인 경우 `/usr/local/bin`, Windows에서는 `%LOCALAPPDATA%\A13N\bin`) |
| `--variant default\|slim\|vm`        | `A13N_ENVD_VARIANT`             | 압축 파일 변형(별도 지정이 없으면 `default`)                                                         |
| `--add-to-path` / `--no-add-to-path` | `A13N_ENVD_ADD_TO_PATH=1` / `0` | 설치 디렉터리를 현재 사용자의 셸 또는 프로필의 `PATH`에 추가할지 선택합니다.                         |

## 기존 설치 업데이트

워커가 서로 다른 버전으로 기동되지 않도록 해당 바이너리를 쓰는 `a13n-envd` 데몬을 먼저 중지한 뒤 내장 업데이터를 실행합니다.

```console
a13n-envd update --check
a13n-envd update
# Pin a specific client-matched version, reinstall, or switch flavors:
a13n-envd update --version 0.12.0
a13n-envd update --version 0.12.0 --variant slim
```

macOS에서 업데이트한 뒤 화면 기록 또는 손쉬운 사용 권한 요청이 다시 나타나면 [macOS 권한 복원](computer-use.md#restore-macos-permissions-after-an-upgrade)을 따르세요. 컨테이너 워크로드는 [샌드박스 이미지](sandbox.md)(`<version>`, `<version>-vm`, `<version>-slim-vm`, `<version>-desktop-vm`), [데몬 구성](configuration.md), [실행 경계](isolation.md)를 참조하세요.
