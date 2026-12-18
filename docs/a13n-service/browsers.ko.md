---
title: 브라우저
description: Service 에이전트에 매니지드 클라우드 브라우저나 컨테이너 기반 Chromium 브라우저를 연결하고, Console에서 화면을 실시간으로 보거나 로그인할 때 직접 제어하는 방법을 알아봅니다.
---

웹사이트 탐색, JavaScript 렌더링, 양식 입력, 스크린샷 캡처 또는 사용자가 직접 로그인해야 하는 작업에는 에이전트에 `browser`를 연결합니다. 브라우저는 [환경](environments.md)과 별도로 관리합니다.

## 브라우저 백엔드 선택하기

| 옵션                                                                | 중지 후 다시 시작할 때 프로필 유지 | Console 실시간 뷰어 및 제어권 인수 | 파일 업로드 및 다운로드 |
| ------------------------------------------------------------------- | ---------------------------------- | ---------------------------------- | ----------------------- |
| **Kubernetes** (`ghcr.io/converge-ai-labs/a13n-browser`)            | 지원(중지 시 PVC 유지)             | 지원                               | 미지원                  |
| **Docker** / **Native** (Linux Service 호스트)                      | 지원                               | 지원                               | 지원(`browser_files`)   |
| **Cloud** (`browserbase`, `kernel`, `browser_use`, `cloudflare`)    | 미지원(임시 세션)                  | 미지원                             | 미지원                  |
| **External CDP** (`ws://` 또는 `wss://` 브라우저 디버거 엔드포인트) | 외부에서 관리                      | 미지원                             | 미지원                  |

## Console에서 빠르게 시작하기

1. 에이전트 리비전에서 `browser` 도구 모음을 활성화하고 [도구 권한](agent-configuration.md#tool-permissions)을 설정합니다.
2. **Providers → Browser providers**에서 공급자(클라우드, Docker, Kubernetes 또는 Native)를 추가한 다음 **Browsers**에서 브라우저를 생성합니다. External CDP URL을 사용한다면 **Browsers**에서 직접 연결합니다.
3. 스레드의 **Browser** 패널을 열고 브라우저와 탭 접근 범위를 선택한 뒤 저장합니다. 이 스레드의 탭만 사용하려면 `thread`, 기존 탭이나 공유 탭을 사용하려면 `global`을 선택합니다.
4. Kubernetes, Docker 또는 Native 브라우저에서는 언제든 **Take control**을 눌러 실시간 뷰어에서 직접 로그인하거나 필요한 단계를 처리합니다. 마치면 **Return control**(**Hand back to agent**)을 누릅니다.

뷰어에서 크기 조정을 지원하면 제어권을 인수하고 **Display**를 엽니다. 패널 크기에 맞추거나 데스크톱 해상도를 지정하거나 선택한 페이지의 CSS 뷰포트를 조정할 수 있습니다. 뷰어 확대·축소는 로컬 화면에만 적용됩니다. 프리셋이 Chromium 자체의 크기 한도를 넘으면 뷰어에 실제 적용된 크기가 표시됩니다. 이전 이미지에서 생성되어 남아 있는 Docker 브라우저는 고정된 데스크톱 크기를 사용합니다.

## 셀프 호스팅 및 클라우드 공급자 설정하기

### Kubernetes

[Helm에서 Kubernetes 브라우저를 활성화](configuration.md#kubernetes-browsers)한 다음 Console에서 Kubernetes 브라우저 공급자를 생성합니다. `cluster: "in-cluster"`로 설정하고 Helm이 출력한 네임스페이스를 사용합니다. CDP와 VNC는 클러스터 내부에만 공개하고 `NetworkPolicy`로 아웃바운드 트래픽을 제한합니다. 브라우저 레시피에 `width`와 `height`를 설정해 초기 데스크톱 크기를 지정합니다.

### Docker 및 Native

`control`과 `worker`가 브라우저 루트 디렉터리와 Docker Engine을 공유하는 Linux 호스트에서 `service.toml`을 설정합니다. Service가 컨테이너에서 실행된다면 호스트 네트워킹을 사용합니다.

```toml
[browsers]
root = "/var/lib/a13n/browsers"
docker_host = "unix:///var/run/docker.sock"
```

`POST /api/v1/browser-providers`로 공급자를 생성합니다. 유형은 `type: "docker"`, `browserbase`, `kernel`, `browser_use`, `cloudflare` 중에서 선택하고 해당 유형의 `config`와 `credential.api_key`를 지정합니다.

## API로 브라우저 예약, 연결 및 바인딩하기

1. **매니지드 브라우저 생성:** `POST /api/v1/browsers`에 `{"provider_id": "...", "name": "Ops browser", "recipe": {}}`를 보냅니다. 기존 브라우저 수준 `ws(s)://` 디버거를 연결하려면 `POST /api/v1/browsers/attach`에 `{"name": "...", "cdp_url": "...", "headers": {}}`를 보냅니다.
2. **스레드에 바인딩:** 새 스레드에는 `POST /api/v1/threads` 요청으로 항목 순서를 지정한 `browser_bindings` 배열을 전달합니다. 기존 스레드의 경우 `GET /api/v1/threads/{thread_id}/browsers`로 조회한 다음 반환된 `ETag`를 `If-Match`에 넣어 같은 경로에 `PUT` 요청을 보냅니다. 첫 번째 항목이 기본 브라우저입니다. 바인딩을 모두 지우려면 `items`를 `[]`로 바꿉니다.

```json
{
  "items": [
    {
      "browser_id": "browser_0123456789abcdef01234567",
      "tab_access": "thread",
      "preparation": "first_use"
    }
  ]
}
```

External CDP는 실행 중인 특정 브라우저 인스턴스 하나에 연결합니다. 엔드포인트 URL과 헤더는 비밀 정보입니다. 경로와 쿼리까지 포함한 전체 브라우저 수준 WebSocket URL을 연결 API에 전달합니다. 외부 서비스에서 재사용할 수 있는 URL을 제공하더라도 브라우저 인스턴스가 그대로 유지된다고 가정하지 않습니다. 예를 들어 [Cloudbrowser 연결 문서](https://cloudbrowser.tv/docs/connections)는 일시 중지한 브라우저를 재개한 뒤 같은 URL로 다시 연결하는 방법을 설명하지만, 재개된 브라우저에서는 새 CDP 대상 ID가 표시될 수 있습니다. 외부 운영자가 인스턴스를 교체하면 새 브라우저 ID를 등록하고 명시적으로 다시 바인딩합니다. URL이나 제목을 대조해 기존 탭 선택을 복구하지 않습니다. 외부 브라우저 연결을 해제하면 Service의 접근 권한만 제거되고 외부 브라우저는 계속 실행됩니다.

- **수명 주기(`If-Match` 필수):** `POST /api/v1/browsers/{id}/prepare`, `/stop`(프로필을 유지하면서 셀프 호스팅 런타임을 일시 중지), `/release`(매니지드 브라우저와 프로필을 삭제하거나 외부 CDP 연결을 해제)를 사용합니다. 셀프 호스팅은 `stop_after_seconds`와 `delete_after_seconds`를, 클라우드는 `idle_seconds`(기본값 `1800`)를 설정합니다.
- **API로 제어권 인수:** `POST /api/v1/browsers/{id}/takeover` → `/viewer` → `/renew` → `/handback` 순서로 호출합니다. 리스 한도는 `service.toml`의 `[control]`에 있는 `browser_control_*` 설정에서 지정합니다.
