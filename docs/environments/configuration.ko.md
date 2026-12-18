---
title: 제공자 설정
description: 검증된 제공자 설정, 레시피, 자격 증명을 구성해 로컬·컨테이너·클라우드 실행 환경을 프로비저닝하고 연결합니다.
---

먼저 [백엔드](index.md#choose-a-backend)를 선택하세요. 그런 다음 대상 입력, 계정 설정, 자격 증명을 별도로 준비합니다.

| 입력                             | 입력 항목                               | 예                                          |
| -------------------------------- | --------------------------------------- | ------------------------------------------- |
| 대상 설정(`environment_model`)   | 워크스페이스와 실행 설정                | 루트 디렉터리, 컨테이너 마운트, 필수 메서드 |
| 계정 설정(`configuration_model`) | 백엔드 위치 및 계정 선택                | Docker Engine, E2B 도메인, HTTP 엔드포인트  |
| 자격 증명(`credential_model`)    | 현재 접근에 쓸 비밀값                   | API 키 또는 HTTP EIP 토큰                   |
| 런타임 협력 객체                 | 호스트가 관리하는 활성 연결 또는 런타임 | 공유 Local Envd 디바이스                    |
| `EnvironmentState`               | 선택한 대상의 저장된 참조               | 컨테이너 또는 샌드박스 식별자               |

`definition.execution_connector(recipe, configuration=..., credential=..., state=...)`로 입력을 검증하고 커넥터를 구성합니다. 실행 리소스가 필요한 시점에 `open()`을 호출하세요. 호스트가 관리하는 연결을 빌리려면 계정 설정과 함께 `runtime=...`을 전달하고 `credential`은 생략합니다.

관리형 대상을 생성하거나 시작하는 단계는 별개입니다. `management.open_provider(configuration=..., credential=...)`로 관리 클라이언트를 얻고 [생명주기와 상태](lifecycle.md)의 절차를 따르세요. 나중에 연결할 수 있도록 대상 상태를 저장하고, 활성 클라이언트는 메모리에 유지합니다. 기존 Envd 세션을 이어가려면 별도의 [세션 복구 힌트](remote-envd.md#state-concurrency-and-recovery)를 사용합니다.

아래에서 백엔드마다 어떤 설정을 선택해야 하는지 설명합니다. 전체 스키마, 기본값, 수치 한도는 [필드 레퍼런스](configuration-reference.md)를 참고하세요.

## 호스트 아웃바운드 연결

HTTP 프록시를 사용하려면 호스트 프로세스 환경에 `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`를 설정합니다. 소문자 변수도 지원합니다. 이 변수들은 호스트가 관리하는 HTTP 연결의 경로를 지정합니다. 디바이스에서 실행되는 명령의 [세션 이그레스](../a13n-envd/egress.md)는 별도로 설정하세요.

TLS 검증은 켠 상태로 두고 비공개 HTTPS 엔드포인트에는 신뢰하는 CA를 사용하세요. 호스트가 관리할 HTTP 클라이언트를 생성하기 전에 `A13N_OUTBOUND_TLS_VERIFY=false`를 설정하면 인증서와 호스트 이름 검사가 꺼집니다. 기존 또는 외부에서 공급한 클라이언트, 공급업체 SDK, WebSocket 전송은 각자의 TLS 설정을 유지합니다. 엔드포인트와 CA 설정은 [원격 Envd](remote-envd.md#connect-to-an-existing-http-daemon)를 참고하세요.

## Direct Local

1. [빠른 시작](getting-started.md) 예제와 같이 `root.path`에 호스트의 기존 디렉터리 절대 경로를 지정합니다.
2. 파일 작업만 허용하는 기본 설정을 유지하거나, [명령 예제](commands.md)를 따라 허용할 실행 파일을 추가합니다.
3. 셸 구문이 필요하면 고유 ID, 실행 파일 절대 경로, 필요시 고정 인수, `posix` 또는 `powershell` 방언으로 셸 프로필을 추가합니다. 지원되는 POSIX 셸의 로그인 모드는 명시적으로 켭니다. PowerShell 프로필은 로그인 모드를 지원하지 않습니다.
4. 환경 변수 접근을 선택합니다. `inherit_environment`의 기본값은 false입니다. `allowed_environment_keys`가 빈 목록이면 명시적으로 설정하거나 해제하는 키를 모두 거부합니다. 허용할 키를 나열하거나 `None`으로 모든 키를 허용하세요.

루트 설정은 쓰기를 허용합니다. 참조 전용 Harness 마운트로 제공하려면 마운트가 허용할 수 있는 최대 권한에서 쓰기 작업을 제외하세요. Direct Local은 호스트 계정으로 동작하며 OS 샌드박스를 제공하지 않습니다. 상태를 저장하지 않으므로 커넥터는 `state=None`을 사용합니다.

제공자 리소스 한도는 파일 값, 동시 프로세스, 명령의 실제 경과 시간, 보관 출력에 적용됩니다. 도구의 표시 한도와는 별개입니다. 기본값은 [필드 레퍼런스](configuration-reference.md)에서 확인하세요.

## Local Envd

Local Envd는 두 수준에서 설정합니다.

1. **디바이스 시작.** 호스트 런타임에 `LocalEnvdLaunchConfiguration`으로 실행 ID, 파일시스템 샌드박스, 네트워크 모드, 기본 디렉터리, 실행 파일 루트, 셸 프로필, 리소스 한도를 제공합니다. 실행 파일 루트와 셸 프로필은 비어 있는 상태로 시작합니다. 사용 가능한 격리 기능은 [호스트 경계](../a13n-envd/isolation.md)에서 결정됩니다.
2. **세션과 디렉터리 뷰 선택.** `LocalEnvdEnvironmentConfiguration.session`에 작업 디렉터리, 샌드박스, `egress_mode`, `egress`, 생명주기, 명령 선택 등 시작 정책을 넣습니다. 바깥쪽의 `working_directory`는 디렉터리 뷰를 고르고, `required_methods`와 `expected_boundary`는 그 결과로 만들어진 실행을 검증합니다. 호스트가 공유 세션을 관리하면 여러 뷰가 세션 하나를 빌릴 수 있습니다. 파일시스템 정책은 워커가 접근할 수 있는 범위를, 뷰의 작업 디렉터리는 작업을 시작할 위치를 정합니다.

작업 디렉터리를 생략하면 디바이스 기본값을 사용합니다. 실행의 대상 선택을 저장하는 호스트는 작업을 받기 전에 디렉터리를 명시적으로 확정합니다. 출력 한도는 서로 맞아야 합니다. 미리보기는 각 스트림 한도에 들어가야 하고, 세션마다 두 스트림 용량을 예약하며, 세션의 스풀은 디바이스 할당량 안에 있어야 합니다.

공유 `LocalEnvdProviderRuntime`은 빌려 쓰는 모든 실행이 닫힐 때까지 유지하세요. 이후 런타임을 별도로 닫거나 비동기 컨텍스트에서 나옵니다. 실행을 닫으면 빌린 리소스를 반환합니다. 공유 세션의 소유자는 마지막 반환에서 세션 연결을 분리하고 복구 상태를 보존합니다. Local Envd는 라이브러리 호출자와 Harness UI에서 사용할 수 있으며 Service는 이 제공자를 지원하지 않습니다.

## Docker

대상 설정, 이미지 요건, 공유 Engine 클라이언트는 [Docker 런타임](providers.md#docker-runtime)을 참고하세요. 필드 레퍼런스에서 `DockerRecipe`는 대상을 관리하고 `DockerEnvironmentConfiguration`은 선택한 대상에 연결합니다.

## 클라우드 제공자

계정 설정, 자격 증명, 런타임 차이, 데스크톱 준비는 [클라우드 제공자](cloud-providers.md)를 참고하세요. [필드 레퍼런스](configuration-reference.md#cloud-providers)는 고정 대상 Harness 입력과 자동 이미지 또는 스냅샷을 준비할 수 있는 Service 관리 레시피를 구분합니다. 커넥터를 생성하는 단계에서는 과금 대상이 생성되지 않습니다.

### E2B

설정과 백엔드 한도는 [E2B](cloud-providers.md#e2b-runtime)를 참고하세요.

### Daytona

설정과 백엔드 한도는 [Daytona](cloud-providers.md#daytona)를 참고하세요.

### Modal

설정과 백엔드 한도는 [Modal](cloud-providers.md#modal)을 참고하세요.

### Vercel Sandbox

설정과 백엔드 한도는 [Vercel Sandbox](cloud-providers.md#vercel-sandbox)를 참고하세요.

### Fly.io Sprites

설정과 백엔드 한도는 [Fly.io Sprites](cloud-providers.md#flyio-sprites)를 참고하세요.

### boxd

설정과 백엔드 한도는 [boxd](cloud-providers.md#boxd)를 참고하세요.

### kosa8

설정과 백엔드 한도는 [kosa8](cloud-providers.md#kosa8)을 참고하세요.

## 원격 HTTP / WebSocket Envd

1. 외부에서 관리하는 디바이스를 등록하거나 선택합니다. 디바이스는 `RemoteEnvdStateData.device_id`로 식별합니다.
2. `RemoteEnvdEnvironmentConfiguration.session`에 시작 정책을 설정합니다. 여기에는 선택적인 `egress_mode`와 참조만 하는 `egress`도 포함됩니다. 바깥쪽 `working_directory`에는 디렉터리 뷰를 설정하고 `required_methods`와 선택적 `expected_boundary`를 지정하세요. 세션에 부여하는 권한은 데몬 배포 설정의 상한을 넘을 수 없습니다.
3. 전송을 설정합니다. HTTP에는 `endpoint`와 별도 `HttpEnvdCredential`을 사용하고, WebSocket에는 호스트에서 인증한 커넥터 또는 런타임을 사용합니다.
4. 실행을 열어 세션을 획득하고 사용 후 닫습니다. 대상 프로비저닝과 중지, 제거, 연결 유지는 계속 외부 소유자가 담당합니다.

HTTP 초기화 타임아웃은 기본 10초, 요청 타임아웃은 30초, 처리 중인 동시 요청은 최대 32개입니다. 비공개 링크에서 평문 연결을 사용하려면 명시적으로 켜야 합니다. WebSocket 연결 타임아웃은 기본 10초이며 호스트 런타임이 연결과 프로토콜 설정을 관리합니다. 이 제공자 타임아웃은 저수준 클라이언트의 기본값과 별개입니다.

전송 설정은 [원격 Envd](remote-envd.md), 직접 세션을 조작하는 방법은 [Python EIP 클라이언트](../a13n-envd/python-client.md)를 참고하세요.
