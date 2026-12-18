---
title: 설치 및 업그레이드
description: uv tool install로 터미널 TUI와 브라우저 WebUI가 포함된 Harness UI를 설치하고, 설치 확인과 업그레이드 방법을 알아봅니다.
---

일반적인 사용에는 배포 패키지를 설치합니다. 하나의 패키지에 터미널 인터페이스와 미리 빌드된 브라우저 WebUI 에셋이 들어 있습니다. 먼저 [uv](https://docs.astral.sh/uv/getting-started/installation/)를 설치합니다.

## Harness UI 설치

1. Harness UI를 독립된 도구 환경에 설치합니다.

   ```console
   uv tool install a13n-harness-ui
   ```

2. 셸이 명령을 찾을 수 있는지 확인합니다.

   ```console
   a13n-harness-ui --help
   ```

   명령 사용법과 하위 명령이 표시됩니다. 명령을 찾을 수 없다면 `uv tool update-shell`을 실행하고 셸을 다시 시작한 뒤 확인합니다.

3. 에이전트가 작업할 디렉터리에서 실행합니다.

   ```console
   cd your-repository
   a13n-harness-ui
   ```

   `your-repository`를 실제 디렉터리로 바꿉니다. 처음 실행할 때는 [첫 에이전트 설정](setup.md)을 따라 합니다. 마지막에 테스트 메시지를 보내 파일 및 셸 도구와 별도로 모델 연결을 확인할 수 있습니다.

## WebUI

같은 설치본을 브라우저에서 사용하려면 다음 명령을 실행합니다.

```console
a13n-harness-ui webui
```

출력된 로그인 링크를 열고 포그라운드 서버를 계속 실행해 둡니다. WebUI에는 별도의 초기 설정 안내가 있습니다. 호스트의 네이티브 파일과 터미널 공유는 기본으로 켜져 있습니다. 끄려면 `a13n-harness-ui webui --no-share-computer`로 시작합니다. 다른 사용자와 액세스를 공유하기 전에는 [WebUI](webui.md)를 확인합니다.

### Browser Use 요구 사항

선택 기능인 호스트 브라우저는 WebUI 클라이언트와 별개로 Linux 또는 macOS의 WebUI 호스트에서 실행됩니다. 호환되는 브라우저와 플랫폼별 디스플레이 또는 데스크톱 권한이 필요합니다. 요구 사항, 설치, 첫 페이지 탐색은 [호스트 브라우저 설정](host-browser.md#first-time-setup)을 따릅니다. `--no-share-computer`는 이 브라우저와 네이티브 파일 및 터미널 공유를 모두 끕니다.

## 업그레이드

같은 데이터 루트를 사용하는 설치본은 모두 함께 업그레이드합니다.

1. 해당 설치본의 TUI와 WebUI 프로세스를 종료합니다.

2. uv tool로 설치했다면 다음 명령을 실행합니다.

   ```console
   a13n-harness-ui update
   ```

   `PATH`에 `uv`가 있어야 하며 추가 확인 없이 진행됩니다. Windows에서는 실행 파일을 교체할 수 있도록 명령이 업데이트 창을 연 뒤 종료됩니다. 창에 성공 메시지가 표시되면 Enter 키를 눌러 닫습니다. macOS와 Linux에서는 명령이 끝날 때까지 기다립니다.

   Linux의 uv 도구 디렉터리가 ZFS에 있으면 파일 복제 오류를 피하기 위해 기본값으로 `UV_LINK_MODE=copy`를 사용합니다. `UV_LINK_MODE`를 지정하면 기본값을 바꿀 수 있습니다.

   설치 프로그램의 종료 상태가 필요한 스크립트에서는 `uv tool upgrade a13n-harness-ui`를 직접 실행합니다. ZFS에서 직접 업그레이드하려면 [업데이트 문제 해결](automation-and-troubleshooting.md#update-harness-ui-and-the-envd-runtime)을 참고합니다. Windows에서 종료 코드가 0이면 업데이트 창으로 작업이 넘어갔다는 뜻입니다. 다른 방식으로 설치했다면 처음 설치에 사용한 패키지 관리자를 사용합니다.

3. 같은 데이터 루트를 사용하는 모든 설치본을 업그레이드한 후 애플리케이션을 다시 시작하고 열려 있는 WebUI 페이지를 새로 고칩니다.

새 버전을 시작하기 전에 같은 데이터 루트를 쓰는 설치본을 모두 업데이트합니다. 현재 체크포인트는 페이로드 코덱 `2`를 사용하며, 코덱 `1`만 지원하는 이전 애플리케이션은 새로 작성한 체크포인트를 읽을 수 없습니다. 체크포인트 형식이 크게 바뀌는 버전으로 넘어가거나 버전을 혼용 또는 다운그레이드하기 전에는 릴리스 노트를 확인합니다. 호환되지 않는 형식으로 전환하기 전에는 백업을 남겨 둡니다.

Harness UI는 터미널과 WebUI의 **Settings → Diagnostics → About**에 사용 가능한 릴리스를 표시합니다. 이번 실행에서만 확인을 건너뛰려면 `--no-update-check`를 사용합니다. 이후 실행에도 적용하려면 루트 YAML에 `process.update_check: false`를 설정합니다. [업데이트 및 로그](automation-and-troubleshooting.md#logs-updates-and-exit)를 참고합니다.

### 종속성 호환성

패키지 관리자로 Harness UI를 업그레이드하면 호환되는 Harness, Stream Protocol, Envd Client, 로깅 라이브러리도 함께 결정됩니다. 종속성 해석에 실패하면 해당 환경에서 직접 고정한 버전을 확인하고 제약을 완화합니다.

### Sandbox 런타임

Full Control은 Envd를 다운로드할 필요가 없습니다. Sandbox는 업그레이드한 경우를 포함해 필요할 때 설치된 `a13n-envd-client`와 맞는 데몬 버전을 가져옵니다. 버전이 `0.0.0`인 소스 빌드에서는 검증한 `a13n-envd` 실행 파일을 명시적으로 지정합니다. [Envd 설치](../a13n-envd/installation.md)를 참고합니다.

## 소스에서 실행

Harness UI를 개발하거나 `main` 기준으로 문서의 동작을 재현할 때 이 방법을 사용합니다. 먼저 [CONTRIBUTING.md](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md)의 개발 요구 사항을 설치한 뒤 실행합니다.

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
make a13n-harness-ui
```

이 Make 타깃은 잠금 파일에 맞춰 종속성을 동기화하고 [번들 설정 스킬](skills-and-content-plugins.md#built-in-configuration-skill)을 다시 빌드한 뒤, 시작 시 업데이트 확인을 건너뛰고 실행합니다. 브랜치를 전환한 뒤에는 다시 실행합니다. 문서를 편집한 뒤 스킬만 다시 빌드하려면 `make a13n-harness-ui-skills`를 실행합니다.

이 문서의 소스는 `main`을 기준으로 합니다. 배포된 릴리스와 차이가 있다면 해당 릴리스의 문서와 메타데이터에서 지원 설정을 확인합니다.

## 다음 단계

[첫 에이전트를 설정](setup.md)하고 모델 계정을 연결한 뒤 응답을 확인합니다.
