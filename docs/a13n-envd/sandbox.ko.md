---
title: 샌드박스 이미지
description: 영속 워크스페이스 볼륨과 비root 실행을 지원하는 a13n-envd 공식 컨테이너 이미지(standard, slim, desktop, VM 변형)를 사용합니다.
---

`ghcr.io/converge-ai-labs/a13n-sandbox`는 `a13n-envd`를 세 가지 컨테이너 변형으로 제공합니다. 태그는 `X.Y.Z` / `latest`, `-slim`, `-desktop`이며 main 빌드에는 `dev*`를 사용합니다.

| 변형       | 구성 요소                                                                              | 주요 용도                                                 |
| ---------- | -------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| `standard` | Envd, Python 3.13, uv, Node 24, pnpm, Git, C/C++ 도구, Chromium, `agent-browser`, 스킬 | 코딩과 브라우저 작업용 기본 샌드박스(`sandbox` 1000:1000) |
| `desktop`  | 표준 도구 체인에 감독 프로세스가 관리하는 Xvfb와 Openbox를 추가                        | GUI Computer Use(`execution="envd_http"`, `desktop=true`) |
| `slim`     | Envd, 최소 셸 및 유틸리티, CA 인증서, tini(Python, Node, sudo, 브라우저 제외)          | 경량 파일·명령 데몬 또는 커스텀 베이스 이미지             |

저장소 루트에서 `make image-sandbox`(`-slim`, `-desktop`)와 `make image-check-sandbox`를 실행해 로컬 빌드와 기본 동작 확인을 진행합니다.

## 독립 실행 또는 Harness UI와 함께 실행

- **호스트가 관리하는 stdio(`-i`는 유지하고 `-t`는 생략):**

```bash
docker volume create agent-workspace
docker run --rm -i \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest
```

- **Harness UI로 아웃바운드 연결:**

```bash
docker volume create agent-envd-state
docker volume create agent-workspace
docker run --rm --name agent-sandbox \
  --mount type=volume,source=agent-envd-state,target=/var/lib/a13n-envd \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest \
  a13n-envd connect https://host.example.com --host work
```

페어링은 [Harness UI에 연결](configuration.md#connect-to-harness-ui)을 참조하세요. Service를 사용한다면 [외부 HTTP 대상 등록](../environments/remote-envd.md#connect-to-the-service)을 따릅니다.

## Service에서 관리하는 Docker 데스크톱

`a13n-sandbox:local-desktop`을 빌드하거나 배포된 `-desktop` 태그를 사용하고 `execution="envd_http"`와 `desktop=true`를 지정합니다. 자세한 내용은 [Service Computer Use](../a13n-service/computer-use.md#create-a-docker-desktop)를 참조하세요.

- 이미지는 비공개 Bearer 토큰을 `/var/lib/a13n-envd/http-token`에 권한 `0600`으로 작성하고 Xvfb, Openbox, Envd(컨테이너 포트 `8888`)를 감독합니다.
- 사람이 실시간으로 제어권을 넘겨받게 하려면(`desktop_assistance: true`) 브라우저에서 접근 가능한 `desktop_viewer_url`을 컨테이너 포트 `6081`로 라우팅합니다. [데스크톱 제어](../a13n-service/computer-use.md#desktop-access-prerequisites)를 참조하세요.

## 기본값, 스킬과 재정의

- **실행 계정과 sudo:** `tini` 아래에서 root로 시작하고 명령과 파일 작업은 `sandbox`(`1000:1000`, `/workspace`)로 실행합니다. standard와 desktop은 컨테이너 내에서 암호 없는 `sudo`를 허용합니다. 권한 상승을 차단하려면(`no_new_privs`) `-e A13N_ENVD_ALLOW_SUDO=false`를 지정합니다.
- **워크스페이스 스킬:** 시작할 때 `a13n-sandbox-init`이 번들 스킬 중 누락된 항목을 `/workspace/.agents/skills`에 추가합니다. 진입점을 바꾸는 네이티브 Docker 제공자 구성에서는 `init_script: a13n-sandbox-init`을 설정합니다.
- **아웃바운드 네트워크 제어:** [필수 네임스페이스 기능](egress.md)을 제공하는 Linux 런타임을 준비하고 `A13N_ENVD_EGRESS_MODE=controlled`를 설정한 뒤 `session.open`에 `egress` 정책을 전달합니다.
