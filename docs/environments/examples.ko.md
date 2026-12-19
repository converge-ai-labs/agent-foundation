---
title: 내장 제공자 예제
sidebarTitle: 내장 예제
description: Direct Local, Local Envd OS 샌드박스, Docker 컨테이너 대상 관리와 파일·셸 실행을 보여 주는 실행 가능한 Python 스크립트입니다.
---

[`examples/environment-provider`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider)를 실행해 대상 생성과 실행 열기를 누가 담당하고, 실행을 닫은 뒤 무엇이 남는지 확인하세요. 먼저 Direct Local에서 오프라인으로 파일 쓰기와 읽기를 확인합니다. 다른 예제는 로컬 데몬, 관리형 Docker 컨테이너, 원격 연결을 추가합니다. 실행에는 Harness, Docker 관리에는 Service를 쓰며 에이전트나 모델 자격 증명은 필요하지 않습니다. 클라우드 백엔드는 [클라우드 제공자](cloud-providers.md#cloud-providers)를 참고하세요.

## 설치

Python 3.13 이상과 `uv`가 준비된 저장소 체크아웃에서 독립 예제 프로젝트를 설치합니다.

```bash
cd examples/environment-provider
uv sync --locked
```

별도 안내가 없으면 아래 명령은 이 디렉터리에서 실행합니다. 이 프로젝트는 실행용 `a13n-harness`와 Docker 대상 생성·제거용 `a13n-service`를 설치합니다. 애플리케이션 전체를 복사할 때는 두 패키지를 모두 유지하세요. 실행만 한다면 Harness로 충분합니다.

## Direct Local

예제에 사용할 워크스페이스 디렉터리를 선택합니다. 예제는 필요하면 디렉터리를 만들고 `provider-example.txt`를 씁니다. 같은 이름의 기존 파일이 있으면 덮어씁니다.

```bash
uv run environment-provider-example direct_local --workspace /absolute/path/to/workspace
```

출력에 `read: hello from direct_local`, `state: none`, `workspace preserved: True`가 표시되는지 확인하세요. 명령이 끝나면 워크스페이스의 `provider-example.txt`를 확인합니다.

프로그램은 커넥터를 만들고 실행 하나를 엽니다. `/provider-example.txt`를 쓰고 다시 읽은 뒤 실행을 닫습니다. 파일과 디렉터리는 호스트 소유로 남습니다. Direct Local은 호스트 계정을 사용하며 운영체제 수준의 격리를 제공하지 않습니다.

## Local Envd

[Envd 운영](../a13n-envd/index.md)에 따라 네이티브 실행 파일을 설치하거나 빌드한 뒤 절대 경로를 전달합니다.

```bash
uv run environment-provider-example local_envd --executable /absolute/path/to/a13n-envd
```

`read: hello from local_envd`가 표시되고 워크스페이스가 남아 있어야 합니다. 디렉터리를 선택하려면 `--workspace /absolute/path/to/workspace`를 추가하세요. 기본값은 현재 디렉터리 아래 `.environment-provider-example/local-envd-workspace`입니다. `--executable`을 생략하면 `A13N_ENVD_EXECUTABLE`, `PATH` 순으로 찾습니다.

애플리케이션의 두 수명 범위를 확인하세요. `LocalEnvdProviderRuntime`이 로컬 디바이스를 소유하고, 커넥터를 열 때마다 작업 디렉터리가 고정된 독립 세션을 소유합니다. 실행을 닫으면 세션을 반환합니다. 예제는 이어서 호스트 런타임도 닫지만 워크스페이스는 그대로 둡니다.

## Docker

현재 계정에서 사용할 수 있는 Docker 데몬을 시작하세요. 저장소 루트에서 예제의 기본 이미지를 빌드하고 Docker 예제를 실행합니다.

```bash
make image-sandbox
cd examples/environment-provider
uv run environment-provider-example docker
```

이미지는 `a13n-sandbox:local`입니다. `--image IMAGE`로 호환되는 다른 이미지를 선택할 수 있습니다. `first read`와 `re-entry read`가 같은 값을 출력한 뒤 `target destroyed: True`가 표시되어야 합니다.

예제의 생명주기는 다음과 같습니다.

1. 관리 제공자로 컨테이너를 만들고 반환된 상태를 보관합니다.
2. 상태로 커넥터를 구성합니다. 실행을 열어 파일을 쓰고 다른 실행을 열어 파일을 읽습니다.
3. 각 실행을 닫되 컨테이너는 남겨 둡니다.
4. 대상을 제거하려면 관리 제공자의 `destroy()`를 명시적으로 호출합니다.

프로덕션 호스트는 실행을 열기 전에 관리 상태를 발행하세요. 할당이 실패하거나 취소되면 `observed_environment_state(error, fallback)`로 관찰한 참조를 복구해 발행합니다. 실행 계층은 관리 상태를 갱신하지 않으며 중지된 대상을 재개하거나 없어진 대상을 교체하지도 않습니다. 호스트가 상태를 발행하는 절차는 [생명주기](lifecycle.md)를 참고하세요.

## Harness와 함께 사용

호스트에서 커넥터를 준비하고 Harness 실행 객체를 빌드했으면 [Harness 실행 환경 가이드](../a13n-harness/environments.md#supply-a-source)의 `PreparedSource` 구현으로 커넥터를 감싸세요. 다음 연동 예제는 이 객체들이 이미 있다고 가정합니다.

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

Harness는 사용하는 마운트마다 새 실행을 열고 닫습니다. 모델에 실행 환경 도구를 제공하려면 `DynamicEnvironmentCapability`를 추가하세요. 전체 오프라인 워크플로는 [에이전트 애플리케이션 예제](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app)를 참고하세요.

## HTTP 및 WebSocket Envd

네이티브 실행 파일이 준비됐으면 예제 디렉터리에서 두 전송 예제 중 하나를 실행하세요. 바이너리가 다른 곳에 있으면 실행 파일 경로를 바꿉니다.

```bash
uv run environment-provider-example remote_envd_demo \
  --transport http --executable ../../target/debug/a13n-envd
uv run environment-provider-example remote_envd_demo \
  --transport websocket --executable ../../target/debug/a13n-envd
```

각 예제는 자체 임시 데몬을 시작하고 커넥터 하나의 서로 다른 세션을 통해 파일을 쓰고 읽은 뒤 `independent Sessions: True`를 표시합니다. 실행을 닫아도 데몬은 유지됩니다. 이후 예제의 운영 코드가 데몬을 중지하고 임시 워크스페이스를 제거합니다.

기존 데몬에 연결하거나 자체 호스트 WebSocket 핸들러를 구현하려면 [원격 Envd](remote-envd.md)로 이어가세요.

## 검증

오프라인 스모크 테스트에는 위 Direct Local 명령을 사용하세요. Envd와 Docker 예제는 각각의 런타임이 필요합니다. 독립 예제 프로젝트를 변경했다면 저장소 루트에서 `make examples-check-all`을 실행해 린트, 타입 검사, 테스트, 빌드를 진행합니다.
