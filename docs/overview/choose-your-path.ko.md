---
title: 시작 방법 선택
description: Service, Harness, Harness UI의 실행 방식, 상태 저장, 주요 사용자를 비교하고 목표에 맞는 제품을 선택합니다.
---

Agent Foundation의 핵심 실행 엔진은 **Harness**입니다. Python SDK를 애플리케이션에 내장하거나, 대화형 작업 환경인 **Harness UI**를 쓰거나, 팀 플랫폼인 **Service**를 셀프 호스팅하는 세 가지 방법이 있습니다.

구체적인 작업 흐름과 확인할 결과는 [a13n 활용 사례](https://a13n.dev/use-cases/)(영어)에서 확인하세요.

먼저 만들거나 실행하려는 작업에 맞춰 시작점을 고르세요.

| 목표                                                     | 준비물                                            | 시작 문서                                                    |
| -------------------------------------------------------- | ------------------------------------------------- | ------------------------------------------------------------ |
| **팀에서 공유할 에이전트 플랫폼 배포**                   | Docker Compose, 모델 공급자 API 키                | [Service 빠른 시작](../a13n-service/get-started.md)          |
| **팀이 배포한 에이전트 사용**                            | Console URL, 계정, 워크스페이스 `run` 권한        | [Console 사용](../a13n-service/use-platform.md)              |
| **애플리케이션에서 매니지드 에이전트 호출**              | Service URL, 워크스페이스 API 키, 저장된 에이전트 | [애플리케이션 연결](../a13n-service/connect-application.md)  |
| **고객사 클라우드에 셀프 호스팅 에이전트 워크플로 제공** | 고객사 인프라 접근 권한, 승인된 모델 계정         | [고객 환경에 직접 배포](../a13n-service/forward-deployed.md) |
| **Python 애플리케이션에 에이전트 실행 내장**             | Python 3.13 이상, `uv` (오프라인 모델로 시작)     | [Harness 빠른 시작](../a13n-harness/getting-started.md)      |
| **저장소에서 에이전트와 대화하며 작업**                  | Harness UI, 모델 구독 또는 API 키                 | [Harness UI 설정](../a13n-harness-ui/setup.md)               |

## 실행 모델 비교

세 제품 모두 Harness로 에이전트를 실행합니다. 사용자 인증, 상태 저장, 프로세스 수명 주기를 담당하는 주체는 제품마다 다릅니다.

```mermaid
flowchart TB
    Console["Console"] -->|"구성, 테스트, 확인"| Service["Service 배포"]
    Client["사용자 애플리케이션"] -->|"SDK 또는 HTTP API"| Service
    Process["사용자 Python 프로세스"]
    Workbench["Harness UI: 터미널 또는 브라우저"]
    Service -->|"관리형 워커"| Harness["Harness가 에이전트 실행"]
    Process -->|"프로세스 내 SDK"| Harness
    Workbench -->|"로컬 작업 환경"| Harness

    class Console,Client,Process,Workbench app
    class Service,Harness a13n
```

| 항목                          | Service                                                          | Harness                                                                                      | Harness UI                                                                 |
| ----------------------------- | ---------------------------------------------------------------- | -------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| **주요 사용자**               | 플랫폼 엔지니어, 팀 관리자, 애플리케이션 팀                      | 에이전트 백엔드를 직접 만드는 Python 개발자                                                  | 개인 개발자, 도구를 직접 만드는 사용자, 신뢰할 수 있는 소규모 팀           |
| **에이전트 실행 위치**        | PostgreSQL에서 실행 리스를 획득한 전용 워커 프로세스             | 사용자 Python 애플리케이션 프로세스                                                          | 로컬 컴퓨터 또는 연결한 실행 환경                                          |
| **상태 및 인증 책임**         | Service가 조직, 워크스페이스, RBAC, 자격 증명, 체크포인트를 관리 | 애플리케이션이 인증, 인가, 데이터베이스 저장을 담당                                          | 신뢰할 수 있는 인스턴스 내에서 로컬 SQLite 데이터베이스와 YAML 설정을 공유 |
| **클라이언트 연결이 끊길 때** | 워커가 접수한 실행을 백그라운드에서 계속 처리                    | 애플리케이션이 작업 취소와 백그라운드 실행을 제어                                            | 브라우저 탭을 닫아도 WebUI 서버가 진행 중인 실행을 계속 처리               |
| **브라우저 인터페이스**       | **Console** (멀티테넌트 워크스페이스 관리 및 디버깅)             | 자체 프런트엔드 (또는 [Stream Protocol](../a13n-stream-protocol/index.md)을 통한 AG-UI 연동) | **WebUI** (대화, 파일, Git 변경 사항, 터미널 공유)                         |

제품에서 배포된 Service를 호출하려면 **[Service SDK](../a13n-service/sdks.md)**(Python, TypeScript, Go, Rust)를 설치하세요. 자체 Python 프로세스에서 에이전트를 실행하려면 \*\*`a13n-harness`\*\*를 설치하세요.

## 구성 요소 개별 사용

Agent Foundation의 기반 패키지는 Python이나 Rust 시스템에서 각각 독립적으로 사용할 수 있습니다.

| 필요한 작업                                                                                      | 구성 요소와 문서                                    |
| ------------------------------------------------------------------------------------------------ | --------------------------------------------------- |
| 로컬 디렉터리, Docker, 클라우드 샌드박스에서 파일 읽기, 셸 명령 실행, 프로세스 관리              | [실행 환경](../environments/index.md)               |
| EIP를 통해 OS 수준 샌드박스와 이그레스 도메인 정책을 적용하고 Computer Use와 장치 원격 측정 사용 | [Envd](../a13n-envd/index.md)                       |
| Harness 실행 이벤트를 타입이 지정된 AG-UI 스트림으로 변환하고 체크포인트 재생                    | [Stream Protocol](../a13n-stream-protocol/index.md) |
| 라이브러리와 실행 프로그램에 구조화된 JSON 로그와 콘솔 로그 설정                                 | [로깅](../a13n-logging/index.md)                    |
| PyPI 배포 이름, Python 임포트 경로, 실행 가능한 예제 확인                                        | [패키지 목록](packages.md)                          |
