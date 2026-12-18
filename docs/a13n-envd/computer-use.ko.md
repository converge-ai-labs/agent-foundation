---
title: 데스크톱 제어(Computer Use)
description: Envd를 통해 Linux, macOS, Windows 데스크톱의 화면을 캡처하고, 포인터와 키보드로 조작하며, 네이티브 접근성 트리를 조회합니다.
---

`a13n-envd`에서 `computer_use`를 활성화하면 이미지를 처리할 수 있는 에이전트가 화면을 관찰하고, 포인터나 키보드 입력을 보내고, 네이티브 접근성 트리를 조회하고, 클립보드 텍스트를 읽거나 쓸 수 있습니다.

## 플랫폼 요구 사항

| 플랫폼  | 데스크톱 요구 사항                                                                         | 입력 및 참고 사항                                                     |
| ------- | ------------------------------------------------------------------------------------------ | --------------------------------------------------------------------- |
| macOS   | 로그인된 GUI 세션과 **화면 기록(Screen Recording)** 및 **손쉬운 사용(Accessibility)** 권한 | 포인터, 키 조합, `computer_type_text`, 스크롤                         |
| Linux   | 인증된 X11 (`DISPLAY` 및 `XAUTHORITY`, RandR 1.5, XKB, XTEST가 필요하며 Wayland 미지원)    | 포인터, 키 조합, 스크롤 단계. 텍스트는 클립보드에 쓴 뒤 붙여넣습니다. |
| Windows | 로그인되어 있고 잠금이 해제된 대화형 사용자 데스크톱                                       | 포인터, 스캔 코드 기반 키 조합, `computer_type_text`, 스크롤 단계     |

Computer Use를 사용하려면 Envd OS 샌드박스를 끄고(`sandbox.mode = "disabled"`) 이그레스를 `inherit`로 설정해야 합니다.

## 데스크톱 연결과 바인딩

1. 대상 그래픽 세션의 터미널에서 `--computer-use true` 옵션을 사용해 Envd를 페어링합니다.

```console
a13n-envd connect https://your-harness-ui.example.com --computer-use true
```

2. WebUI의 **Settings → Environments**에서 인증 코드를 승인하고 OS에 필요한 데스크톱 권한을 부여합니다. Envd는 최대 `A13N_ENVD_COMPUTER_USE_PERMISSION_TIMEOUT_MS`만큼 기다립니다(기본값 120초).
3. 프로젝트 또는 스레드에 디바이스를 **Full control** 권한으로 연결합니다. 읽기 전용으로 관찰할 때는 `environment.computer.describe`, `.observe`, `.zoom`처럼 명시적인 `permission_ceiling`을 지정할 수도 있습니다.

### 업그레이드 후 macOS 권한 복구하기

`a13n-envd` 바이너리를 교체하면 설정 스위치가 여전히 켜져 있어도 macOS의 TCC 권한이 무효화될 수 있습니다.

1. Envd를 중지하고 **시스템 설정 → 개인정보 보호 및 보안**에서 \*\*손쉬운 사용(Accessibility)\*\*과 **화면 기록(Screen Recording)** 항목을 엽니다.
2. `a13n-envd` 바이너리(또는 실행 앱)를 삭제한 뒤 다시 추가합니다. 두 권한을 모두 켜고 Envd를 다시 시작합니다.

## 화면, 입력, 클립보드 도구

| 도구                                                                  | 용도                                                                                             |
| --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| `computer_describe` / `computer_observe`                              | 디스플레이 목록을 조회하고 스크린샷을 캡처합니다 (`observation_id`, 최대 변 길이 256–2048 px).   |
| `computer_zoom`                                                       | `observation_id`에서 고해상도 세부 영역을 잘라냅니다. 클릭에는 계속 전체 화면 좌표를 사용합니다. |
| `computer_click`, `computer_move`, `computer_drag`, `computer_scroll` | 가장 최근 `observation_id`의 좌표로 포인터를 조작합니다.                                         |
| `computer_type_text`, `computer_press_keys`                           | 유니코드 텍스트를 입력하거나(macOS/Windows) `["meta", "v"]` 같은 키 조합을 누릅니다.             |
| `computer_read_clipboard`, `computer_write_clipboard`                 | 최대 16 KiB의 UTF-8 클립보드 텍스트를 읽고 씁니다 (`environment.computer.*_clipboard`).          |

## 네이티브 접근성

Envd는 macOS(AX), Windows(UIA), Linux X11(`org.a11y.Bus`를 사용하는 AT-SPI)에서 의미 기반 UI 트리와 액션을 정해진 범위 내에서 제공합니다.

- **읽기 도구:** `computer_accessibility_describe`, `_roots`, `_inspect`, `_find`, `_read`, `_range`, `_range_read`를 사용하려면 `environment.computer.a11y_*`를 허용합니다.
- **변경 도구:** `computer_ax`, `computer_uia`, `computer_atspi`를 통해 호출할 각 네이티브 액션을 `permission_ceiling`에 명시적으로 허용합니다(예: `environment.computer.ax_perform_action`, `uia_invoke`).

## Python EIP 클라이언트 예제

```python
from a13n_envd_client.eip.v1 import ComputerRegion

async with session.observe_computer(max_dimension=1280) as reader:
    screenshot = b"".join([chunk async for chunk in reader])
    obs = reader.opened.observation

async with session.zoom_computer(
    observation_id=obs.observation_id,
    region=ComputerRegion(left=0, top=0, right=obs.width // 2, bottom=obs.height // 2),
) as reader:
    detail = b"".join([chunk async for chunk in reader])
```
