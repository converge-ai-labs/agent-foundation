---
title: 제공자 및 런타임 설정
sidebarTitle: 제공자 및 런타임
description: Local Envd와 Docker의 호스트 로컬 런타임을 설정하고, 공유 데몬 풀을 관리하며, 런타임 정리와 대상 제거를 분리합니다.
---

제공자는 세 부분으로 설정합니다. 레시피는 대상을 설명하고 계정 설정과 자격 증명은 백엔드에 접근하는 데 쓰이며 런타임은 공유 클라이언트를 유지합니다. [백엔드 선택](index.md#choose-a-backend)에서 시작한 뒤 아래에서 해당 설정을 따르세요. 자체 어댑터는 [제공자 플러그인](provider-plugins.md)으로 추가합니다.

## 내장 제공자

[백엔드 선택 표](index.md#choose-a-backend)에서 백엔드와 네이티브 또는 Envd 실행 방식을 선택하세요. 생성, 중지, 재개, 삭제는 대상 관리에서 처리합니다. 이 페이지는 호스트가 소유하는 런타임 클라이언트를 다룹니다. 클라우드 계정, 데스크톱 준비, 백엔드 한도는 [클라우드 제공자](cloud-providers.md), 카탈로그 확장은 [제공자 플러그인](provider-plugins.md)을 참고하세요.

공유 디바이스 런타임을 빌려 쓰는 작업이 모두 끝날 때까지 런타임을 열어 두세요. Envd 실행마다 작업 디렉터리가 고정된 독립 세션을 엽니다. 실행 리소스는 세션이 소유하지만 테넌트 인가와 컨테이너 할당은 호스트가 담당합니다. 샌드박스나 제어 이그레스를 배포하기 전에 [현재 전제 조건을 확인하고 이미지를 검증](../a13n-envd/egress.md#verify-a-sandbox-image)하세요.

## Local Envd 런타임

호환되는 `a13n-envd` 바이너리를 설치한 뒤 호스트 소유 런타임을 구성합니다.

```python
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)

runtime = LocalEnvdProviderRuntime(
    executable=resolve_a13n_envd_executable(),
    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(),
)
```

명시적으로 지정한 경로, `A13N_ENVD_EXECUTABLE`, `PATH`에서 찾은 플랫폼용 `a13n-envd` 실행 파일 순서로 확인합니다. 환경 변수는 호스트 프로세스에 설정하세요. 라이브러리는 `.env`를 읽거나 바이너리를 설치하거나 Direct Local로 폴백하지 않습니다.

Local Envd 커넥터에 `runtime`을 전달하세요. 처음 획득할 때 공유 디바이스 하나를 시작하고 데몬과 클라이언트의 정확한 호환성을 검사합니다. 실행을 열 때마다 독립 세션을 받습니다. 사용 후 실행을 닫고 호스트가 종료될 때 `await runtime.close()`를 호출하세요.

획득하기 전에 실행 샌드박스와 이그레스 설정을 선택하세요. Envd는 호스트 계정, 컨테이너, VM 중 배포 환경에서 제공하는 바깥쪽 경계 안에 이 설정을 적용합니다. 런타임 생성 단계에서는 네이티브 격리를 탐지하지 않습니다. [Local Envd 예제](examples.md#local-envd)를 따르거나 `make local-envd-test`로 실제 제공자 경로를 실행하세요.

## Docker 런타임

관리형 Docker 대상은 다음과 같이 설정합니다.

1. 호스트가 접근할 수 있는 Engine을 `DockerConnectionConfiguration.docker_host`에 설정합니다. 나중에 다시 연결할 때도 같은 Engine에 접근할 수 있어야 합니다. Service의 [Compose 배포](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose)에서 비루트 프로세스의 소켓 접근 예를 확인할 수 있습니다.
2. 실행 방식을 선택합니다. `DockerRecipe`의 기본값은 `execution="native"`(Docker exec)입니다. 이미지의 Envd 데몬을 사용하려면 `execution="envd_http"`로 설정합니다.
3. [기본 이미지](../a13n-service/environments.md#docker-image-versions)를 확인합니다. Service 안정 버전과 RC 버전에서 `DockerRecipe`는 기본적으로 `ghcr.io/converge-ai-labs/a13n-sandbox:1.0.0`을 사용합니다. Service 소스 빌드와 개발 버전, Harness의 `DockerEnvironmentConfiguration`은 기본 태그로 `:dev`를 사용합니다.
4. 리소스 한도와 필요한 호스트 바인드 마운트를 추가합니다. 마운트 `source` 경로는 Engine이 실행되는 머신에 이미 있어야 합니다. `read_only` 기본값은 true이며 Docker 이름 있는 볼륨은 지원하지 않습니다. `/workspace`와 비공개 명령 메타데이터는 컨테이너 자체 파일시스템에 유지하세요.
5. 대상을 생성하고 상태를 저장한 뒤 커넥터를 엽니다. 같은 이미지 태그를 다시 내려받거나 빌드해도 기존 컨테이너는 교체되지 않습니다.

기본 `pull_policy="if_missing"`은 없는 이미지만 내려받습니다. `"never"`를 설정하고 이미지가 없으면 `environment_image_missing`을 보고합니다. 정확한 이미지 식별이 필요하면 불변 다이제스트를 사용하세요. 네이티브 실행 사용자 선택은 레시피의 명시적 `user`, `ai.a13n.environment.user`, 이미지 USER 순으로 확인합니다. 표준 샌드박스 이미지는 UID/GID 1000을 선택합니다.

사용자 정의 네이티브 이미지에는 Linux, Python 3.10 이상, 설정에서 지정한 셸, 쓰기 가능한 `/workspace`와 `/tmp/a13n`이 필요합니다. Git 무시 규칙을 조회하려면 Git도 필요합니다. `init_script`는 새 컨테이너에서 실행되며 초기화에 실패해도 자동으로 재실행되지 않습니다. 초기화 도우미의 요청 타임아웃은 일반 셸 실행 시간과 별개입니다. 일반 변수는 `environment`에 넣고 레시피 필드에는 비밀값을 넣지 마세요. `memory_gb`는 십진 GB, `cpus`는 코어 단위입니다. `disable_network=true`는 Docker의 `none` 네트워크를 선택합니다. 대상을 제거해도 외부 바인드 마운트 데이터는 보존됩니다.

HTTP EIP에서는 워커가 접근할 수 있는 호스트와 바인드 주소로 연결의 `envd_http`를 설정합니다. Service는 이미지 진입점을 유지하고 컨테이너의 8888번 포트를 Docker가 지정한 호스트 포트에 게시합니다. 호환 Envd 이미지를 사용하고 네트워크는 활성화된 상태로 두세요. 이 경로는 이미지에서 실행 ID를 정하므로 레시피의 `user` 재정의를 거부합니다. 관찰 가능하고 입력을 받을 수 있는 데스크톱의 준비 상태도 검사하려면 `desktop: true`를 추가합니다. 평문 HTTP는 루프백이나 명시적으로 신뢰하는 비공개 링크에서만 사용합니다. Console에서의 절차는 [Docker 데스크톱 만들기](../a13n-service/computer-use.md#create-a-docker-desktop)를 따르세요.

헤드리스 Envd에는 배포에 맞는 공식 `-slim` 샌드박스 태그와 `execution="envd_http"`, `desktop=false`를 선택하세요. 관리 부트스트랩과 자격 증명 읽기에는 POSIX 셸과 기본 유틸리티만 필요합니다. 네이티브 Docker 파일 작업에는 컨테이너 안의 Python도 필요합니다.

사용자 정의 베이스로는 호환 요건을 갖춘 래퍼 이미지를 빌드하세요. 호환되는 Envd 바이너리와 공통 `a13n-sandbox-entrypoint`를 설치하고, 세션 사용자와 쓰기 가능한 워크스페이스를 준비한 뒤 Dockerfile에서 래퍼와 데몬 명령을 선택합니다. Service는 선언된 진입점과 명령으로 이미지를 root로 시작하므로 이미지에 Envd가 미리 설치돼 있어야 합니다. 바이너리 아키텍처와 사용자 공간 요건도 맞추세요. 예를 들어 glibc 바이너리는 glibc 사용자 공간과 짝지어야 합니다. 데스크톱 래퍼에는 데스크톱 런처와 그 의존성도 포함합니다.

Harness를 내장한 호스트는 자체 Engine 클라이언트를 빌려 줄 수 있습니다.

```python
import docker
from a13n_harness.providers.environment.docker.runtime import DockerProviderRuntime, DockerSDKEngine

engine = DockerSDKEngine(docker.from_env())
runtime = DockerProviderRuntime(engine=engine)
# Construct and use Environment instances with this runtime, then:
# await engine.close()
```

빌려준 Engine은 사용하는 작업이 끝날 때까지 열린 상태로 두고 호스트 종료 시 닫으세요. 레지스트리 인증, 자격 증명 도우미, 미러, 프록시는 Docker 클라이언트 설정을 사용합니다.

네이티브 실행은 이미지 진입점을 재정의하고 Docker init을 활성화하며 실행 사이에도 컨테이너를 유지합니다. 도구의 상대 경로는 `/workspace`에서 시작하고 절대 경로는 컨테이너 안을 가리킵니다. Harness는 여기에 통합 마운트 접두사를 붙입니다. 실행을 닫으면 로컬 관찰 리소스는 해제하지만 컨테이너와 백그라운드 프로세스는 유지합니다. 재진입할 때는 저장된 컨테이너를 사용합니다. 컨테이너가 없다는 사실이 확인되면 관리 계층이 명시적으로 다음 작업을 결정해야 합니다. 일시적인 네트워크 오류로 상태 확인이 실패했다면 대상이 제거됐다고 판단하기 전에 다시 조회하세요.

네이티브 Docker는 파일, 셸, 프로세스 제어, 출력 관찰을 제공합니다. 포트와 Computer Use에는 `envd_http`가 필요합니다. 기존 네이티브 레시피를 바꾸는 것만으로 데몬이 설치되지는 않습니다. HTTP EIP는 세션을 닫아도 데스크톱을 유지하고 중지 후 시작하면 파일은 보존하되 GUI 상태를 새로 만듭니다. 시작 절차와 권한은 [관리형 데스크톱 이미지 규약](../a13n-envd/sandbox.md#managed-docker-desktop-in-service)을 참고하세요.

## 클라우드 제공자

[클라우드 제공자 설정과 한도](cloud-providers.md#cloud-providers)를 참고하세요.

### 재연결과 생명주기

[클라우드 제공자 설정과 한도](cloud-providers.md#reconnection-and-lifecycle)를 참고하세요.

### E2B 런타임

[클라우드 제공자 설정과 한도](cloud-providers.md#e2b-runtime)를 참고하세요.

### E2B 데스크톱 준비

[클라우드 제공자 설정과 한도](cloud-providers.md#e2b-desktop-preparation)를 참고하세요.

### Daytona

[클라우드 제공자 설정과 한도](cloud-providers.md#daytona)를 참고하세요.

### Modal

[클라우드 제공자 설정과 한도](cloud-providers.md#modal)를 참고하세요.

### Vercel Sandbox

[클라우드 제공자 설정과 한도](cloud-providers.md#vercel-sandbox)를 참고하세요.

### Fly.io Sprites

[클라우드 제공자 설정과 한도](cloud-providers.md#flyio-sprites)를 참고하세요.

### boxd

[클라우드 제공자 설정과 한도](cloud-providers.md#boxd)를 참고하세요.

### kosa8

[클라우드 제공자 설정과 한도](cloud-providers.md#kosa8)를 참고하세요.

### 내장 애플리케이션 설정

[클라우드 제공자 설정과 한도](cloud-providers.md#embedded-configuration)를 참고하세요.

### 클라우드 검증

[클라우드 제공자 설정과 한도](cloud-providers.md#cloud-validation)를 참고하세요.

## 제공자 카탈로그와 플러그인

[제공자 카탈로그와 플러그인](provider-plugins.md#provider-catalog-and-plugins) 절차를 따라 신뢰하는 플러그인을 선택하거나 배포하세요.
