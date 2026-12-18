---
title: 명령 참조
description: a13n-harness-ui의 모든 CLI 하위 명령, 전역 플래그, 대화형 TUI 슬래시 명령(/agent, /model, /steer, /goal, /resume)을 설명합니다.
---

셸 명령으로 Harness UI를 시작하고 관리합니다. 슬래시 명령으로 TUI 안에서 대화를 제어합니다. 아래에서 작업을 고른 뒤 정확한 인수는 참조 목록에서 확인합니다.

| 원하는 작업                      | 명령                                              | 가이드                                            |
| -------------------------------- | ------------------------------------------------- | ------------------------------------------------- |
| 첫 에이전트 설정                 | `a13n-harness-ui setup`                           | [첫 설정](setup.md)                               |
| 터미널에서 대화                  | `a13n-harness-ui`                                 | [TUI 사용](everyday-use.md)                       |
| 브라우저에서 대화                | `a13n-harness-ui webui`                           | [WebUI](webui.md)                                 |
| ACP 편집기 또는 클라이언트 연결  | `a13n-harness-ui acp`                             | [Agent Client Protocol](agent-client-protocol.md) |
| 스크립트에서 프롬프트 한 번 실행 | `a13n-harness-ui run "PROMPT" --format json`      | [자동화](automation-and-troubleshooting.md)       |
| 설정 파일 찾기 또는 검증         | `a13n-harness-ui config path` / `config validate` | [설정](configuration.md)                          |
| 로컬 실행 확인                   | `a13n-harness-ui environment status`              | [실행 환경](environments-and-projects.md)         |
| 인증 확인                        | `a13n-harness-ui auth status`                     | [모델 및 계정](models-and-authentication.md)      |

## 셸 호출

```console
a13n-harness-ui [GLOBAL OPTIONS] [COMMAND] [COMMAND OPTIONS]
```

전역 옵션은 명령 앞에 둡니다. 다음 예에서는 기본값이 아닌 설정 트리를 검증합니다.

```bash
a13n-harness-ui --config ./a13n-harness-ui.yaml config validate
```

`COMMAND`를 생략하면 TUI가 열립니다. `a13n-harness-ui run --help`처럼 어느 수준에서나 `-h` 또는 `--help`를 사용할 수 있습니다. 도움말과 `--version`은 앱, 데이터베이스, 모델, 실행 환경을 초기화하기 전에 종료합니다.

대문자 인수에는 실제 값을 넣습니다. 구문 설명의 대괄호는 선택적 인수를 나타냅니다. 표에서 파서 기본값과 [설정](configuration.md)에서 읽어 오는 값을 구분합니다.

### 전역 옵션

| 옵션                    | 값                        | 지정 시 동작                                                                         |
| ----------------------- | ------------------------- | ------------------------------------------------------------------------------------ |
| `--config`              | YAML 경로                 | 설정 트리를 선택합니다. 기본 루트는 `~/.a13n-harness-ui/a13n-harness-ui.yaml`입니다. |
| `--data-root`           | 디렉터리 경로             | 로컬 데이터 루트를 재정의합니다.                                                     |
| `--resume`              | 스레드 ID                 | 저장된 대화를 엽니다.                                                                |
| `--agent`               | 에이전트 ID               | 새 대화의 에이전트를 선택합니다.                                                     |
| `--environment-mode`    | `full-control`, `sandbox` | 새 대화의 내장 모드를 선택합니다.                                                    |
| `--environment-profile` | 프로필 ID                 | 새 대화의 사용자 지정 프로필을 선택합니다.                                           |
| `--display`             | `concise`, `detailed`     | `display.mode`를 재정의합니다. 설정의 기본값은 `concise`입니다.                      |
| `--no-update-check`     | 플래그                    | 이번 실행에서 터미널 또는 WebUI 업데이트 확인을 건너뜁니다.                          |
| `--version`             | 플래그                    | 설치 버전을 출력하고 종료합니다.                                                     |

옵션은 기본으로 지정되지 않으며 플래그는 기본값이 false입니다. `--environment-mode`와 `--environment-profile`은 함께 사용할 수 없습니다. `--resume`은 새 대화용 에이전트, 실행 환경, 제목 재정의와 함께 사용할 수 없습니다. 먼저 대화를 재개하고 TUI에서 선택을 바꿉니다.

## 하위 명령

각 제목은 `a13n-harness-ui` 뒤에 오는 하위 명령입니다. `--format text|json`의 기본값은 `text`입니다. 인증 및 플러그인 명령은 로컬 저장소를 변경할 수 있으며 `config` 조회는 애플리케이션 상태도 엽니다.

### `webui`

브라우저용 서버를 포그라운드에서 시작합니다. 다른 컴퓨터에 공개하기 전에 [WebUI 액세스 설정](webui.md)을 마칩니다.

| 옵션                                                              | 기본값        | 용도                                                                 |
| ----------------------------------------------------------------- | ------------- | -------------------------------------------------------------------- |
| `--host ADDRESS`                                                  | `127.0.0.1`   | IPv4 또는 IPv6 리스너 주소.                                          |
| `--port PORT`                                                     | `8765`        | 1~65535 범위의 TCP 포트.                                             |
| `--apikey KEY`, `--api-key KEY`                                   | 미지정        | `A13N_HARNESS_UI_API_KEY`를 재정의합니다. 셸 인수에 값이 노출됩니다. |
| `--dangerous-skip-permissions`, `--dangerously-bypass-permission` | 꺼짐          | Web 인증을 끄고 에이전트 권한은 유지합니다.                          |
| `--share-computer` / `--no-share-computer`                        | 켜짐          | 서버 OS 계정으로 호스트 파일, Git 변경, 터미널을 공유합니다.         |
| `--browser-no-sandbox` / `--browser-sandbox`                      | 샌드박스 켜짐 | `A13N_HARNESS_UI_BROWSER_NO_SANDBOX`를 재정의합니다.                 |

`--no-share-computer`는 호스트 브라우저 패널, 검색, 자동화도 끕니다. 호스트 공유는 에이전트 권한과 별개입니다.

Chromium 샌드박스를 켜고 루트가 아닌 계정으로 브라우저 호스트를 실행합니다. 별도로 격리한 호스트라면 샌드박스 비활성화를 명시적으로 선택할 수 있습니다. 이를 지정하지 않은 루트 실행은 거부합니다. 환경 변수가 샌드박스를 꺼도 `--browser-sandbox`로 보호를 되살릴 수 있습니다. [브라우저 실행 파일 재정의](configuration.md#host-browser)는 별도로 설정합니다.

### `envd update`

앱을 열지 않고 네이티브 Envd를 업데이트합니다. 해당 설치본을 사용하는 데몬을 먼저 중지합니다. 실행 파일을 따로 지정하지 않으면 Python 클라이언트가 선택한 관리형 버전을 준비합니다.

| 옵션                | 기본값 | 용도                                                                           |
| ------------------- | ------ | ------------------------------------------------------------------------------ |
| `--executable PATH` | 미지정 | `PATH`의 독립 실행 파일을 업데이트합니다.                                      |
| `--version VERSION` | 미지정 | 네이티브 버전을 정확히 지정합니다. 관리형 설치는 클라이언트 버전에 고정됩니다. |
| `--check`           | 꺼짐   | 설치하지 않고 업데이트를 확인합니다.                                           |
| `--force`           | 꺼짐   | 선택한 버전을 다시 설치합니다. `--check`와 함께 사용할 수 없습니다.            |

업데이트 절차는 [Envd 유지 관리](automation-and-troubleshooting.md#logs-updates-and-exit)를 참고합니다.

### `update`

현재 uv tool 설치본을 즉시 업그레이드합니다. 추가 인수를 받거나 두 번째 확인을 요청하지 않습니다. TUI나 설정 마법사도 시작하지 않습니다.

### `setup`

첫 설정 절차를 대화형으로 실행하여 모델, 컨텍스트 예산, 실행 권한을 지정합니다. 컨텍스트, 추론, 도구 검토, 서브에이전트, 지침을 직접 선택하려면 `--advanced`를 추가합니다.

### `add agent`

기존 에이전트와 기본값을 유지하면서 에이전트를 추가합니다. 추론, 도구 검토, 지침을 사용자 지정하려면 `--advanced`를 추가합니다.

### `add model`

에이전트를 만들거나 변경하지 않고 재사용할 수 있는 모델을 추가합니다. 구독 컨텍스트와 추론 설정을 조정하려면 `--advanced`를 추가합니다.

### `run`

프롬프트를 한 번 제출하고 작업이 끝나면 종료합니다. 스크립트에 스레드 ID, 상태, 구조화된 결과가 필요하면 `--format json`을 사용합니다.

```bash
a13n-harness-ui run "Reply with one short sentence." --format json
```

| 인수 또는 옵션                     | 기본값 | 용도                                                    |
| ---------------------------------- | ------ | ------------------------------------------------------- |
| `PROMPT`                           | 필수   | 프롬프트 텍스트. 공백이 있으면 따옴표로 감쌉니다.       |
| `--resume THREAD_ID`               | 미지정 | 저장된 스레드를 이어갑니다.                             |
| `--agent AGENT_ID`                 | 미지정 | 새 스레드의 에이전트를 선택합니다.                      |
| `--environment-mode MODE`          | 미지정 | 새 스레드에 `full-control` 또는 `sandbox`를 선택합니다. |
| `--environment-profile PROFILE_ID` | 미지정 | 새 스레드의 사용자 지정 프로필을 선택합니다.            |
| `--title TITLE`                    | 미지정 | 새 스레드의 이름을 지정합니다.                          |
| `--format text\|json`              | `text` | 출력 형식을 선택합니다.                                 |

`run`은 항상 무인 모드로 동작합니다. 승인이 필요한 작업에는 대화형 인터페이스를 사용합니다. `run --resume`은 스레드의 저장된 프로젝트와 루트를 유지합니다. 보류 중인 결정으로 인해 실행을 수락하지 못하면 대화형 인터페이스에서 해결한 뒤 재시도합니다.

### `acp`

macOS, Linux, Windows에서 `stdin`과 `stdout`으로 [Agent Client Protocol v1](agent-client-protocol.md)을 제공합니다. 진단은 `stderr`로 출력합니다.

| 옵션           | 기본값 | 용도                                                                                       |
| -------------- | ------ | ------------------------------------------------------------------------------------------ |
| `--unattended` | 꺼짐   | 클라이언트에 일회성 승인 요청을 전달하는 대신 사람의 입력이 필요한 도구를 숨깁니다.        |
| `--setup`      | 꺼짐   | 모델을 연결할 수 있도록 대화형 `setup`을 엽니다. `--unattended`와 함께 사용할 수 없습니다. |

전역 `--config`, `--data-root`, `--no-update-check` 플래그는 `acp` 앞에 지정합니다. ACP는 프로토콜을 통해 스레드를 선택하고 설정된 에이전트와 실행 환경 기본값을 사용하므로 `--resume`, `--agent`, `--environment-mode`, `--environment-profile`은 거부합니다.

### `storage compact`

로컬 SQLite 메타데이터 데이터베이스의 미사용 공간을 회수합니다. 실행하기 전에 선택한 데이터 루트를 쓰는 모든 Harness UI 앱과 외부 SQLite 클라이언트를 닫습니다. 데이터베이스 크기의 최대 두 배에 해당하는 여유 공간을 마련합니다.

| 옵션                     | 기본값 | 용도                                                            |
| ------------------------ | ------ | --------------------------------------------------------------- |
| `--busy-timeout SECONDS` | 30초   | SQLite 잠금의 최대 대기 시간(0~60초). 잠금 대기에만 적용됩니다. |

### `config path`

`configuration_path`와 `data_root`를 출력합니다. 첫 번째 값으로 루트 YAML과 같은 위치의 리소스 디렉터리를 찾습니다. `--format text|json`을 받습니다.

### `config validate`

선택한 소스 트리를 검증하고 로컬 YAML 및 스키마 오류 또는 기능 경고를 보고합니다(`--format text|json`). 이후 테스트 프롬프트를 보내 제공업체 또는 MCP 연결을 확인합니다.

### `config show`

수락된 설정을 확인합니다. `--format text|json`을 받습니다. 파일 편집 내용이 검증을 통과하지 못했다면 현재 디스크의 파일과 수락된 설정이 다를 수 있습니다.

### `config subagents`

패키지가 제공하는 서브에이전트와 각 역할의 포함 여부를 나열합니다. `--format text|json`을 받습니다.

### `import subagents`

외부 서브에이전트 정의를 변환한 결과를 미리 봅니다. 후보를 확인한 뒤 `--apply`를 붙여 다시 실행하면 가져올 수 있는 정의를 기록합니다.

```bash
a13n-harness-ui import subagents --product codex --scope project --project-root .
```

| 옵션                  | 기본값    | 용도                                        |
| --------------------- | --------- | ------------------------------------------- |
| `--product PRODUCT`   | 필수      | `claude-code`, `cursor`, `codex` 중 하나.   |
| `--scope SCOPE`       | 필수      | `user` 또는 `project`.                      |
| `--project-root PATH` | 미지정    | 소스 디렉터리. `project` 범위에 필수입니다. |
| `--user-home PATH`    | 사용자 홈 | `user` 범위에서 사용할 원본 홈 디렉터리.    |
| `--apply`             | 꺼짐      | 가져올 준비가 된 모든 후보를 기록합니다.    |
| `--format text\|json` | `text`    | 출력 형식을 선택합니다.                     |

가져오면 변환한 서브에이전트 파일이 기록됩니다. [에이전트 설정](agents-and-subagents.md)에서 사용할 역할을 선택합니다.

### `plugin install`

`plugin install REPOSITORY`로 Git에서 콘텐츠 플러그인을 설치합니다. 저장소에 여러 플러그인이 있으면 `--plugin ID`를 사용하고 브랜치, 태그, 커밋을 지정하려면 `--ref REF`를 사용합니다. 두 옵션 모두 기본적으로 지정되지 않습니다. `--format text|json`을 받습니다.

### `plugin list`

설치한 콘텐츠 플러그인과 편집 가능한 디렉터리 목록을 조회합니다. `--format text|json`을 받습니다.

### `plugin uninstall`

`plugin uninstall PLUGIN_ID`로 플러그인을 삭제합니다. 추가 확인 없이 설치 디렉터리와 로컬 편집을 영구 삭제하므로 먼저 변경 사항을 백업합니다. `--format text|json`을 받습니다.

### `environment list`

선택 가능한 실행 환경 모드와 프로필을 나열합니다. `--format text|json`을 받습니다.

### `environment status`

로컬 Envd 설치 및 런타임 상태를 확인합니다. 다운로드하거나 데몬을 시작하거나 데스크톱 권한을 요청하지 않습니다. `--format text|json`을 받습니다.

### `environment check`

저장된 기본값은 유지하면서 내장 프로필을 준비하고 사용 가능 여부를 확인합니다. 준비 과정에서 대응하는 Envd 버전을 다운로드할 수 있습니다.

```bash
a13n-harness-ui environment check --profile environment-envd
```

`--profile`은 `environment-native`, `environment-envd`, `environment-desktop`, `environment-sandbox`를 받으며 기본값은 `environment-envd`입니다. `--format text|json`도 받습니다. 종료 코드 `0`은 준비 완료, `1`은 준비 실패를 나타냅니다.

`environment-desktop`을 사용하려면 먼저 Runtime 설정에서 Computer Use를 켜고 Harness UI를 다시 시작합니다. 검사 과정에서 Harness 호스트의 OS 권한을 요청할 수 있습니다. [로컬 Envd 설정](environments-and-projects.md#manage-local-envd)을 참고합니다.

### `environment configure`

프로필을 준비한 뒤 새 대화의 기본값으로 저장합니다. `--profile`은 필수이며 `environment check`와 같은 값을 받습니다. `--format text|json`도 받습니다.

성공 시 `0`으로 종료합니다. 준비가 실패하면 `1`로 종료하고 이전 기본값을 유지합니다. 기존 스레드의 선택은 바뀌지 않습니다. 데스크톱을 준비하려면 `environment check`와 같은 요구 사항을 충족해야 합니다.

### `doctor`

앱 및 확장 진단을 확인합니다. `--format text|json`을 받습니다. 보고된 증상에 따른 다음 확인은 [문제 해결](automation-and-troubleshooting.md)을 참고합니다.

### `extensions`

설치된 확장과 OAuth 모델 제공업체 진단을 나열합니다. `--format text|json`을 받습니다.

### `app-sdk types`

`app-sdk types DESTINATION`으로 설치된 App Plugin 브라우저 SDK v1의 TypeScript 선언을 내보냅니다. 표준 출력에 쓰려면 대상에 `-`를 지정합니다.

```bash
a13n-harness-ui app-sdk types app-sdk-v1.d.ts
```

### `auth status`

`auth status [PROVIDER]`로 모델 인증 상태를 확인합니다. 제공업체는 선택 사항으로 `chatgpt`, `codex`, `grok`, `copilot` 또는 설치된 OAuth 모델 제공업체의 키를 받습니다. `--format text|json`을 받습니다.

### `auth key list`

저장된 API 키 참조를 나열하고 비밀 값은 반환하지 않습니다. `--format text|json`을 받습니다.

### `auth key set`

`auth key set REFERENCE`로 키를 저장합니다. 예를 들어 `auth key set key-primary`를 실행합니다. 화면에 표시되지 않는 프롬프트에 비밀 값을 입력합니다. 명령줄에는 참조만 남습니다.

### `auth key delete`

`auth key delete REFERENCE`로 키를 삭제합니다. `--yes`를 추가하지 않으면 삭제 전 확인합니다. 삭제한 키를 참조하는 모델에는 인증을 위해 대체 키가 필요합니다.

### `auth sources`

`auth sources PROVIDER`로 계정 출처를 나열합니다. 파서는 `chatgpt`, `codex`, `grok`, `copilot`을 받습니다. Copilot은 출처 및 계정 선택을, ChatGPT는 네이티브 등록 선택을 지원합니다. `--format text|json`을 받으며 자격 증명은 노출하지 않습니다.

### `auth select`

현재 데이터 루트의 계정 및 출처 바인딩을 바꿉니다. 먼저 `auth sources copilot`을 실행한 뒤 나열된 로그인 중 하나를 선택합니다.

```bash
a13n-harness-ui auth select copilot --source native --account YOUR_GITHUB_LOGIN
```

`PROVIDER`, `--source`, `--account`는 필수입니다. `--source`는 `native` 또는 `copilot_cli_file`을 받고 호스트가 파일 경로를 해석합니다. 제공업체 구문은 `auth sources`와 같습니다. Copilot은 두 출처를 모두 지원하며 ChatGPT는 `auth sources chatgpt`가 반환한 등록 키와 `native`를 사용합니다. `--format text|json`을 받습니다.

### `auth logout`

`auth logout PROVIDER`로 선택한 로컬 자격 증명을 제거합니다. `chatgpt`, `codex`, `grok`, `copilot` 또는 설치된 OAuth 모델 제공업체 키를 지정합니다. 플러그인은 기본 계정에서 로그아웃합니다. `--format text|json`을 받습니다.

공유 Copilot CLI 파일을 출처로 쓰는 경우 로그아웃은 해당 파일에서 선택한 계정의 지원 토큰 필드도 제거하므로 Copilot CLI에도 영향을 줍니다. 다른 계정은 그대로 유지하며 호스트가 대체 출처를 선택하지 않습니다.

### `login`

`login PROVIDER`로 인증합니다. `chatgpt`, `codex`, `grok`, `copilot` 또는 설치된 OAuth 모델 제공업체 키를 지정합니다.

| 옵션                                        | 기본값          | 용도                                            |
| ------------------------------------------- | --------------- | ----------------------------------------------- |
| `--allow-account-switch`                    | 꺼짐            | 저장된 다른 계정으로 교체할 수 있습니다.        |
| `--device-code` / `--browser`               | `--device-code` | 기기 승인 또는 로컬 브라우저 콜백을 선택합니다. |
| `--method device\|browser\|manual_callback` | 제공업체 기본값 | 선언된 OAuth 방식을 선택합니다.                 |
| `--format text\|json`                       | `text`          | 출력 형식을 선택합니다.                         |

ChatGPT는 기본으로 콜백 URL 붙여넣기를 사용합니다. Codex와 Grok은 로컬 브라우저 콜백을 지원합니다. Copilot은 기기 승인만 지원하며 기본으로 공개 Copilot 앱 ID를 사용하므로 구독자가 OAuth 앱을 등록할 필요가 없습니다. 권한과 호환성은 [Copilot 설정](models-and-authentication.md#github-copilot-subscription)을 참고합니다.

## 슬래시 명령

TUI 입력창에 입력합니다. Tab으로 인수를 자동 완성하고 `/help` 또는 `/?`로 도움말을 확인합니다. 개별 명령은 `/help COMMAND`를 사용합니다. 설정과 로그인은 셸에서 실행하고, 보류 중인 승인이나 질문은 TUI의 대화형 선택기에서 응답합니다.

표는 작업별로 명령을 묶습니다. 작업 중 사용 가능 여부는 파서가 명령을 받는다는 뜻이며 대상은 여전히 사용 가능한 상태여야 합니다. 에이전트 작업 중 Enter를 누르면 초안 텍스트와 첨부를 방향 조정 입력으로 보냅니다.

### 대화 및 입력

| 명령                     | 작업 중 | 용도                                                          |
| ------------------------ | ------- | ------------------------------------------------------------- |
| `/new`                   | 아니요  | 새 대화를 시작합니다. 저장된 기록은 유지합니다.               |
| `/btw [question]`        | 예      | 임시 보조 대화를 엽니다.                                      |
| `/resume [thread-id]`    | 아니요  | 저장된 대화를 검색, 미리 보기, 이름 지정 또는 다시 열기.      |
| `/history`               | 아니요  | 보존된 메시지를 찾아봅니다. Ctrl+T로도 열 수 있습니다.        |
| `/notes`                 | 아니요  | 표시 예산 내에서 저장된 메모를 읽습니다.                      |
| `/goal task description` | 아니요  | 검토와 제한된 후속 실행을 포함한 목표 중심 작업을 시작합니다. |
| `/attach path`           | 예      | 파일 또는 이미지를 초안에 첨부합니다.                         |
| `/paste-image`           | 예      | TUI 호스트의 클립보드에서 이미지를 읽습니다.                  |
| `/recover`               | 아니요  | 보내지 않은 프롬프트를 복원합니다.                            |
| `/review request-id`     | 아니요  | 선택된 이어서 실행할 상태를 기준으로 보류 요청을 확인합니다.  |
| `/steer message`         | 예      | 방향을 조정할 수 있는 루트 작업에 지시를 보냅니다.            |
| `/cancel`                | 예      | 현재 실행을 중지합니다.                                       |
| `/quit`, `/exit`         | 예      | TUI를 종료하고 저장된 대화 상태를 유지합니다.                 |

`/steer`는 따옴표와 줄 바꿈을 포함해 명령 뒤의 메시지를 그대로 보존합니다. 방향 조정은 전역 `input.steering_mode`를 따릅니다. 기본은 즉시 중단 또는 협력적 인계이고, `queued`는 다음 안전한 경계에서 전달합니다. `/cancel`은 새 입력이 들어올 때까지 도구 완료로 인한 자동 재개도 차단합니다. 개별 도구를 취소하려면 별도 명령이 필요합니다.

### 모델과 실행 환경 선택

| 명령                                   | 작업 중 | 용도                                                                        |
| -------------------------------------- | ------- | --------------------------------------------------------------------------- |
| `/agent [agent-id]`                    | 아니요  | 모델, 지침, 도구를 포함한 에이전트를 선택합니다.                            |
| `/model [model-id\|default\|defaults]` | 아니요  | 모델을 재정의하거나 기본값을 복원하거나 전역 미디어 이해를 설정합니다.      |
| `/fast [on\|off\|ultrafast\|reset]`    | 아니요  | 세션 내 Fast/Ultrafast 설정을 선택합니다.                                   |
| `/pro [on\|off\|reset]`                | 아니요  | Pro/Standard 추론 모드를 선택하거나 모델을 따릅니다.                        |
| `/thinking [level]`                    | 아니요  | 모델이 지원하는 추론 수준을 선택합니다.                                     |
| `/environment [mode]`                  | 아니요  | 이후 턴의 로컬 실행 방식을 바꿉니다.                                        |
| `/import`                              | 아니요  | 외부 서브에이전트를 미리 보고 필요하면 상위 설정을 상속하도록 활성화합니다. |
| `/config`                              | 아니요  | 설정 파일의 위치를 확인합니다.                                              |

`/model`은 프로젝트에 재정의한 모델을 기억합니다. `default`는 세션의 재정의와 저장된 선택을 지웁니다. `defaults`는 Save/Cancel을 제공하는 전역 미디어 이해 편집기를 엽니다. Fast 선택은 세션 내에서만 유효합니다.

`/thinking`과 자동 완성은 선택한 모델이 지원하는 값을 사용합니다. `default`는 설정값을 상속합니다. 어댑터에 따라 `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`를 명시적으로 고를 수 있습니다. 알 수 없는 모델은 설명과 함께 `default`만 제공하며 지원하지 않는 수준은 거부합니다.

`/environment`는 지원되는 환경에서 `full-control`, `envd`, `desktop`, `sandbox`를 받습니다. `envd`와 `desktop`은 런타임을 준비한 뒤 현재 스레드의 다음 턴에 적용할 프로필을 바꿉니다. 전체의 새 대화 기본값은 유지합니다. 실패 시 이전 선택을 유지합니다.

### 상태와 표시

| 명령                                                                        | 작업 중 | 용도                                                                             |
| --------------------------------------------------------------------------- | ------- | -------------------------------------------------------------------------------- |
| `/help [command]`, `/?`                                                     | 예      | 도움말과 단축키 표시.                                                            |
| `/mode [concise\|detailed]`                                                 | 예      | TUI 표시 상세도(`concise` 또는 `detailed`) 전환.                                 |
| `/theme [auto\|dark\|light]`                                                | 예      | TUI 테마 변경.                                                                   |
| `/mouse [on\|off]`                                                          | 예      | 마우스 휠 입력 캡처 전환. `off`에서는 네이티브 텍스트 선택 및 복사가 가능합니다. |
| `/status`                                                                   | 예      | 모델, 컨텍스트, 실행 환경, 구독 사용량 확인.                                     |
| `/ps`                                                                       | 예      | 관찰한 프로세스와 마지막으로 보고된 상태 확인.                                   |
| `/executions [offset\|cancel execution-id]`                                 | 예      | 보존된 도구 실행을 페이지 단위로 조회하거나 취소 요청.                           |
| `/questions [list\|answer execution-id answers-json\|dismiss execution-id]` | 예      | 비동기 질문 카드나 선택기를 열고, 하위 명령으로 목록 확인, 응답, 닫기.           |
| `/subagents [execution-id\|next]`                                           | 예      | 하위 실행과 보존된 출력 확인.                                                    |
| `/usage [all\|root\|subagents\|details\|subscription\|accounts\|reset]`     | 예      | 스레드 사용량, 구독 한도, 계정, 확인된 Codex 리셋 크레딧 조회.                   |

**F3** 또는 **Alt+Q**는 실행 중에도 인수 없는 `/questions`와 같은 질문 화면을 엽니다. `/questions list`는 실행 ID와 복사할 수 있는 응답 명령을 출력합니다. 예를 들어 `/questions answer exec-id ["Option label",["First choice","Second choice"]]`는 단일 선택 질문과 그 다음 복수 선택 질문에 답합니다. `/questions dismiss exec-id`는 에이전트를 깨우지 않고 요청을 닫습니다.

`/usage details`는 실행별 내역을 덧붙입니다. `all`, `root`, `subagents`는 사용량 범위를 선택합니다. 구독 한도는 스레드 토큰과 비용 합계와 별개입니다. `/executions`는 결과를 소비하지 않고 프로세스 로컬 상태를 읽습니다. `cancel execution-id`는 보존된 해당 실행의 취소를 요청합니다. [도구 실행 제어](webui.md#tool-executions-and-immediate-steering)를 참고합니다.

## 주의가 필요한 작업과 제한

| 동작                                 | 사용 전 확인                                                                                               |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------- |
| `plugin uninstall`                   | 플러그인에서 로컬로 편집한 내용을 백업합니다. 즉시 삭제됩니다.                                             |
| `auth key delete --yes`              | 키 참조를 확인합니다. 이 플래그는 확인 프롬프트를 건너뜁니다.                                              |
| `update`, `envd update`              | 다시 확인하지 않고 설치합니다. 업데이트 알림이 표시되면 `a13n-harness-ui update`로 새 릴리스를 설치합니다. |
| `import subagents --apply`           | 가져온 파일을 기록하므로 먼저 미리보기를 검토합니다.                                                       |
| `run`                                | 항상 무인 모드입니다. 보류된 결정은 대화형 인터페이스에서 처리합니다.                                      |
| `webui --dangerous-skip-permissions` | WebUI HTTP 인증만 끕니다. 에이전트 도구 권한 검사는 계속 적용됩니다.                                       |

## 작업별 가이드

- [설정](setup.md): 모델을 연결하고 첫 프롬프트 보내기.
- [설정 참조](configuration.md): 파일 찾기, 리소스 편집, 변경 검증.
- [모델과 인증](models-and-authentication.md): 라우트 선택과 자격 증명 관리.
- [MCP](mcp.md) 및 [스킬과 콘텐츠 플러그인](skills-and-content-plugins.md): 통합 추가.
- [TUI 사용](everyday-use.md): 입력 작성, 기록 확인, 결정 응답.
- [Agent Client Protocol](agent-client-protocol.md): stdio를 통해 Zed, JetBrains, 헤드리스 ACP v1 클라이언트 연결.
- [자동화와 문제 해결](automation-and-troubleshooting.md): 결과 확인, 오류 진단, 저장된 작업 재개.
