---
title: Envd
sidebarTitle: 개요
description: 환경 상호작용 프로토콜(Environment Interaction Protocol, EIP)을 구현하는 Rust 기반 네이티브 실행 데몬입니다. OS 샌드박스, 이그레스 필터링, Computer Use, 텔레메트리를 지원합니다.
---

Envd는 로컬 컴퓨터, 원격 컴퓨터, 샌드박스에서 파일 작업과 명령 실행을 처리합니다. OS 샌드박스와 이그레스 정책을 적용하고, 공유 데스크톱을 제어하며, 디바이스 메트릭을 수집할 수도 있습니다. 클라이언트는 stdio, HTTP(S), 아웃바운드 역방향 WebSocket 연결을 통해 \*\*환경 상호작용 프로토콜(Environment Interaction Protocol, EIP)\*\*을 사용합니다.

에이전트를 연결하려면 [Harness 환경 프로바이더](../environments/index.md)를 사용하세요. 애플리케이션에서 EIP를 직접 호출하려면 [Python 클라이언트](python-client.md)를 사용하세요. 호스트가 권한과 배포 경계를 정하면 Envd가 선택한 실행 정책을 적용합니다. 환경 프로바이더는 벤더 리소스를 관리하고 연결을 준비합니다.

## 상황별 가이드

| 상황                                               | 가이드                                                                  |
| -------------------------------------------------- | ----------------------------------------------------------------------- |
| Harness UI 사용                                    | [Harness UI 실행 권한](../a13n-harness-ui/environments-and-projects.md) |
| 모델 없이 로컬 EIP 환경 테스트                     | [Local Envd 예제](#try-local-envd)                                      |
| 호환되는 네이티브 실행 파일 설치                   | [설치](installation.md)                                                 |
| 에이전트 개발용 컨테이너 실행                      | [샌드박스 이미지](sandbox.md)                                           |
| 자체 데몬 또는 EIP 전송 계층 운영                  | [구성과 전송 방식](configuration.md)                                    |
| 공유 데스크톱 관찰과 제어                          | [데스크톱 제어(Computer Use)](computer-use.md)                          |
| 명령이 연결할 수 있는 목적지 제한과 자격 증명 삽입 | [세션 이그레스](egress.md)                                              |
| 접근 문제 또는 메서드 누락 진단                    | [실행 경계와 문제 해결](isolation.md)                                   |
| 환경 프로바이더를 통해 연결                        | [원격 Envd](../environments/remote-envd.md)                             |
| EIP 클라이언트 또는 프로바이더 구현                | [Python EIP 클라이언트](python-client.md)                               |
| 세션, 보관된 출력, 결과가 불확실한 작업 관리       | [세션과 출력](operations.md)                                            |

디바이스 리소스 샘플과 최신성, Prometheus 또는 OTLP 내보내기는 [모니터링과 메트릭](monitoring.md)을 참고하세요.

## 제공 기능

세션이 알리는 메서드 목록에서 해당 플랫폼과 실제 적용된 구성에서 사용할 수 있는 작업을 확인합니다.

- 파일을 읽고, 쓰고, 검색하고, 전송합니다.
- 명령을 실행하고, 입력을 보내고, 출력을 수집하고, 프로세스를 중지합니다.
- 포트 상태를 확인하고 포트가 열릴 때까지 기다립니다.
- 활성화된 [공유 데스크톱](computer-use.md)을 관찰하고 제어합니다.
- 작업 결과와 실패 내역을 확인하거나 작업을 취소합니다.

```mermaid
flowchart TB
    Host["호스트 또는 환경 프로바이더"] --> Client["EIP 클라이언트"]
    Client --> Carrier["stdio / HTTP / 역방향 WebSocket"]
    Carrier --> Daemon["하나의 디바이스 세대"]
    Daemon --> SessionA["세션 A: 고정 작업 디렉터리"]
    Daemon --> SessionB["세션 B: 고정 작업 디렉터리"]
    SessionA --> Files["디바이스 파일 시스템"]
    SessionB --> Files

    class Host app
    class Client,Daemon a13n
    class Files store
```

데몬 하나가 여러 세션을 가진 디바이스 하나를 담당합니다. 각 세션은 고정된 작업 디렉터리가 있으며 자체 작업, 프로세스, 출력, 전송, 실행 증거를 관리합니다. 세션은 디바이스의 파일 시스템을 공유하므로 작업 디렉터리만으로 파일 접근이 제한되지는 않습니다. 서로 신뢰하지 않는 워크로드는 호스트가 강제하는 별도 경계에 배치하세요.

## Local Envd 사용해 보기

저장소의 [환경 프로바이더 예제](../environments/examples.md#local-envd)를 실행하면 전용 Envd 디바이스를 통해 파일을 쓰고 읽을 수 있습니다. Rust, `uv`, Python 3.13이 필요합니다. 모델이나 클라우드 계정은 필요하지 않습니다.

1. 저장소 루트에서 Python 클라이언트와 동일한 체크아웃의 Envd를 빌드합니다.
2. 예제 프로젝트 디렉터리로 이동하고 잠금 파일에 따라 의존성을 설치합니다.
3. 빌드한 바이너리로 Local Envd 예제를 실행합니다.

```bash
cargo build --locked --package a13n-envd
cd examples/environment-provider
uv sync --locked
uv run environment-provider-example local_envd \
  --executable ../../target/debug/a13n-envd
```

예제는 stdio로 통신하는 전용 데몬을 시작하고 세션 하나를 엽니다. `provider-example.txt`를 쓰고 읽은 뒤, 실행을 닫아도 워크스페이스가 남는지 보고합니다. 예제가 끝나면 `LocalEnvdProviderRuntime`이 데몬을 종료합니다.

에이전트에서도 같은 경로를 사용하려면 `EnvironmentSource`가 Local Envd 커넥터를 반환하도록 하고 `DynamicEnvironmentCapability`를 활성화합니다. 자세한 절차는 [Harness 통합](../a13n-harness/environments.md)을 참고하세요. 런타임의 `LocalEnvdLaunchConfiguration`에서 실행 계정, 샌드박스 접근 권한, 이그레스, 실행 파일 루트 경로, 셸 프로필, 한도를 설정합니다. [실행 경계](isolation.md)와 [세션 자격 증명 참조](../environments/remote-envd.md#session-egress-and-credential-references)도 참고하세요.

## 수명 주기와 소유권

호스트는 여러 실행에서 `LocalEnvdProviderRuntime` 하나를 재사용할 수 있습니다. 각 실행은 자체 세션을 열고 작업 디렉터리, 필수 메서드, 준비 상태를 확인합니다. 탐색 단계에서는 세션을 열지 않습니다. 실행 하나를 닫거나 취소해도 정상 상태인 공유 디바이스는 나머지 실행에서 계속 사용할 수 있습니다. 디바이스를 닫는 주체는 런타임 소유자입니다. [데몬 수명 주기](configuration.md#lifecycle-and-ownership)를 참고하세요.

## 참고 항목

| 항목                                                                            | 가이드                                                                            |
| ------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| <span id="build-the-matching-binary"></span>호환 바이너리 빌드                  | [호환 바이너리 빌드](installation.md#build-the-matching-binary)                   |
| <span id="install-a-published-binary"></span>배포된 바이너리 설치               | [배포된 바이너리 설치](installation.md#install-a-published-binary)                |
| <span id="isolation-behavior"></span>격리 동작                                  | [격리 동작](isolation.md#isolation-behavior)                                      |
| <span id="minimal-standalone-configuration"></span>독립 실행에 필요한 최소 구성 | [독립 실행에 필요한 최소 구성](configuration.md#minimal-standalone-configuration) |
| <span id="enable-commands"></span>명령 실행 활성화                              | [명령 실행 활성화](configuration.md#enable-commands)                              |
| <span id="carrier-profiles"></span>전송 프로필                                  | [전송 프로필](configuration.md#carrier-profiles)                                  |
| <span id="validate-from-this-repository"></span>이 저장소에서 검증              | [이 저장소에서 검증](isolation.md#validate-from-this-repository)                  |
| <span id="troubleshooting"></span>문제 해결                                     | [문제 해결](isolation.md#troubleshooting)                                         |
| <span id="references"></span>참고 자료                                          | [참고 자료](isolation.md#references)                                              |
