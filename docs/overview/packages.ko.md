---
title: 패키지 카탈로그
description: PyPI 배포 이름, Python 임포트 경로, 네이티브 데몬, 다국어 SDK, 실행 가능한 예제, 릴리스 그룹을 확인합니다.
---

이 카탈로그에서는 Agent Foundation 생태계의 설치 가능한 패키지, 저장소의 소스 디렉터리, 실행 가능한 예제 애플리케이션을 찾을 수 있습니다. 아키텍처에 맞는 제품을 고르려면 [제품 선택 가이드](choose-your-path.md)부터 살펴봅니다.

## Python 패키지

Python 배포 패키지를 설치할 때는 `a13n-harness`처럼 하이픈이 있는 PyPI 이름을 사용하고, 모듈을 임포트할 때는 `a13n_harness`처럼 밑줄을 사용합니다.

| 배포 패키지            | 저장소 경로                     | 용도 및 문서                                                                                                                                                             |
| ---------------------- | ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `a13n-harness`         | `packages/a13n-harness`         | [내장 가능한 Python 에이전트 SDK](../a13n-harness/index.md): 에이전트 구성, 도구, 기능, 상태 영속화, 실행 환경 공급자                                                    |
| `a13n-stream-protocol` | `packages/a13n-stream-protocol` | [AG-UI 스트림 변환기](../a13n-stream-protocol/index.md): Harness 관측 데이터를 타입이 지정된 이벤트로 변환하며 체크포인트를 기준으로 재생할 수 있습니다.                 |
| `a13n-harness-ui`      | `packages/a13n-harness-ui`      | [터미널과 브라우저에서 사용하는 대화형 작업 환경](../a13n-harness-ui/index.md)입니다. [내장 가능한 Python 앱](../a13n-harness-ui/embedding.md)으로도 사용할 수 있습니다. |
| `a13n-envd-client`     | `packages/a13n-envd-client`     | HTTP, WebSocket 또는 stdio를 통해 Envd 세션과 통신하는 [Python EIP 클라이언트](../a13n-envd/python-client.md)입니다.                                                     |
| `a13n-service`         | `packages/a13n-service`         | Console, RBAC, Memory Space, 스케줄, 실행 상태를 복구할 수 있는 워커를 제공하는 [셀프 호스팅 멀티테넌트 에이전트 플랫폼](../a13n-service/index.md)입니다.                |
| `a13n-logging`         | `packages/a13n-logging`         | 라이브러리와 실행 프로그램을 위한 [구조화 로깅 설정](../a13n-logging/index.md)입니다.                                                                                    |

이식 가능한 [Environments](../environments/index.md) 실행 계층은 `a13n-harness`에 포함되며, 에이전트 호스트와 독립형 Python 스크립트에서 모두 사용할 수 있습니다.

## 네이티브 데몬 (Envd)

**Envd**(`crates/a13n-envd`)는 Rust로 작성한 실행 데몬입니다. Environment Interface Protocol(EIP)을 통해 파일 작업, 셸 명령, 백그라운드 프로세스, 보존된 출력 스트림, Computer Use(데스크톱 제어), 기기 텔레메트리를 제공합니다.

- 독립형 호스트 또는 원격 호스트: [데몬을 설치](../a13n-envd/installation.md)하고 [샌드박스 및 이그레스 정책을 구성](../a13n-envd/configuration.md)한 다음 [Python 클라이언트](../a13n-envd/python-client.md)로 연결합니다.
- Harness 및 Harness UI: 로컬 호스트에서 OS 샌드박싱을 사용하려면 `local_envd` 공급자를 선택합니다. Harness UI는 버전이 일치하는 `a13n-envd` 바이너리를 자동으로 가져올 수 있습니다.

## Service SDK와 원격 CLI

Python, TypeScript, Go, Rust용 공식 클라이언트 라이브러리로 애플리케이션을 실행 중인 Service 배포에 연결합니다. 터미널에서 워크스페이스를 운영하려면 Rust SDK 저장소에서 배포하는 `a13n-service-cli`를 사용합니다.

- 언어별 설치 방법과 빠른 시작 코드는 [SDK 및 CLI](../a13n-service/sdks.md)를 참고합니다.
- 전체 엔드포인트 스키마는 [Service HTTP API 레퍼런스](../a13n-service/api-reference/index.md)에서 확인할 수 있습니다.

## 프런트엔드 애플리케이션

| 저장소 경로                     | 용도                                                                                                                 |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `frontend/apps/a13n-console`    | 워크스페이스를 관리하고 Agent Composer를 사용하며 Run을 디버깅하는 Service의 브라우저 인터페이스(**Console**)입니다. |
| `frontend/apps/a13n-harness-ui` | 대화, 파일 트리, Git 변경 사항, Live 음성 모드를 제공하는 Harness UI의 브라우저 인터페이스(**WebUI**)입니다.         |
| `frontend/packages/a13n-ui`     | 공유 React 컴포넌트 라이브러리, 디자인 토큰, 브랜드 에셋입니다.                                                      |
| `frontend/apps/a13n-docs`       | `docs/`와 `proto/a13n-service/openapi.json`에서 생성하여 게시하는 Fumadocs 문서 사이트입니다.                        |
| `frontend/apps/a13n-site`       | 공개 랜딩 페이지와 기술 블로그입니다.                                                                                |

Console과 WebUI의 빌드된 브라우저 에셋은 `a13n-service`와 `a13n-harness-ui`의 Python 휠과 소스 배포본에 포함되어 있으므로 두 애플리케이션 모두 Node.js 런타임 없이 실행할 수 있습니다. 프런트엔드 소스를 개발하려면 [`frontend/README.md`](https://github.com/converge-ai-labs/agent-foundation/blob/main/frontend/README.md)를 참고합니다.

## 실행 가능한 예제 프로젝트

[`examples/`](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/README.md)에서 독립적으로 실행할 수 있는 완전한 애플리케이션을 살펴봅니다.

| 예제 프로젝트                                                                                                               | 실습 내용                                                                |
| --------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| [에이전트 애플리케이션](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/agent-app/README.md)        | 여러 턴에 걸친 오프라인 스트리밍, JSON 상태 영속화, 재시작 후 복구       |
| [실행 환경 공급자](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/environment-provider/README.md)  | Direct Local, Local Envd, Docker 대상의 수명 주기와 파일 및 명령 작업    |
| [기능 및 플러그인](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/plugins/README.md)               | 사용자 정의 기능, Harness 플러그인, 실행 환경 공급자 플러그인, Run 확장  |
| [설치형 공급자 플러그인](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/provider-plugin/README.md) | 사용자 정의 실행 환경 공급자를 패키징하고 Python 진입점을 통해 찾는 방법 |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/mcp-apps/README.md)                       | 대화형 브라우저 UI 위젯을 렌더링하는 stdio MCP 서버 구축                 |

클라우드 및 컨테이너 환경용 스크립트는 [실행 환경 예제](../environments/examples.md)에서 더 찾아볼 수 있습니다.

## 릴리스 그룹과 버전 호환성

구성 요소는 다음 릴리스 그룹별로 배포합니다.

| 릴리스 그룹                      | 버전 규칙                                                                                                                     |
| -------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| **Harness 및 Stream Protocol**   | 항상 정확히 같은 버전으로 함께 릴리스합니다. `a13n-stream-protocol`은 해당 `a13n-harness` 버전을 정확히 고정합니다.           |
| **Envd 및 `a13n-envd-client`**   | Rust 바이너리, 컨테이너 이미지, Python 클라이언트를 항상 정확히 같은 버전으로 함께 릴리스합니다.                              |
| **Service, Harness UI, Logging** | 각자 독립적인 일정으로 릴리스합니다. 패키지 메타데이터에는 검토한 Harness 그룹 버전과 호환되는 의존성 버전 범위를 지정합니다. |

코드를 기여하거나 저장소 경계를 파악하려면 [기여 가이드](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md)와 [저장소 모델 명세](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md)를 참고합니다.
