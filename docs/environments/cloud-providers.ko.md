---
title: 클라우드 제공자 설정 및 한도
sidebarTitle: 클라우드 제공자
description: E2B, Daytona, Modal, Vercel, Sprites, boxd, kosa8 클라우드 샌드박스의 네이티브·Envd 실행 경로와 사용자 정의 데스크톱 이미지를 설정합니다.
---

[실행 환경 개요](index.md#choose-a-backend)에서 클라우드 백엔드를 선택하세요. 입력을 관리할 주체는 [설정](configuration.md)을 참고하고, 반환된 대상은 [생명주기](lifecycle.md)에 따라 저장합니다.

## 클라우드 제공자

Daytona와 Modal은 Envd를 사용합니다. E2B, Vercel, Sprites는 네이티브 파일·셸과 Envd를 모두 지원하며 boxd와 kosa8은 네이티브 파일·셸만 지원합니다. API 키는 자격 증명 저장소에 보관하고 비밀값은 레시피나 저장된 `EnvironmentState`에 넣지 마세요.

| 제공자         | 백엔드 설정                                                                  | 자격 증명 필드             | 자주 쓰는 레시피 설정                                                                                              |
| -------------- | ---------------------------------------------------------------------------- | -------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| E2B            | `domain`, 선택적 `api_url`                                                   | `api_key`                  | `template`, `execution`, `preparation`, `desktop`, `user`, `root`, `allow_internet_access`, `timeout_seconds`      |
| Daytona        | `organization_id`, `target`(기본값 `us`)                                     | `api_key`                  | `snapshot`(`"auto"` 또는 스냅샷 이름), `desktop`, `desktop_assistance`                                             |
| Modal          | 선택적 `workspace`, `app_name`(`a13n-sandboxes`), `environment_name`(`main`) | `token_id`, `token_secret` | `image`(`"auto"` 또는 이미지 ID), `desktop`, `desktop_assistance`, `cpu`, `memory`(MiB), `timeout_seconds`         |
| Vercel Sandbox | `team_id`, `project_id`                                                      | `api_key`(액세스 토큰)     | `execution`, `snapshot`(`"auto"` 또는 ID), `desktop`, `runtime`, `vcpus`, `timeout_seconds`                        |
| Fly.io Sprites | `organization`                                                               | `api_key`(Sprites 토큰)    | `region`, `execution`, `desktop`                                                                                   |
| boxd           | `region`(`fra` 또는 `nyc`), 선택적 `organization`                            | `api_key`                  | `size`(`1x4`~`8x32`), `volumes`, `from_snapshot`, `auto_suspend_timeout_seconds`, `auto_hibernate_timeout_seconds` |
| kosa8          | 없음                                                                         | `api_key`                  | 선택적 `region`(`us` 또는 `us-ash1`), `size`(`2x4`~`16x32`), `image`, `disk_gb`, `docker`, `ttl_seconds`           |

### 재연결과 생명주기

관리 계층으로 대상을 생성하거나 시작하고, 에이전트를 실행하기 전에 반환된 `EnvironmentState`를 영속 저장합니다. 실행마다 고정 대상 커넥터로 연결하고, 작업이 끝나면 관리 계층에서 중지하거나 제거하세요.

| 제공자         | 중지·재개 동작                                                           | 메모리 보존   | 만료 및 유지 조건                                                                                           |
| -------------- | ------------------------------------------------------------------------ | ------------- | ----------------------------------------------------------------------------------------------------------- |
| E2B            | 네이티브 일시 정지·재개 시 디스크를 보존합니다.                          | 예            | 샌드박스 전체의 TTL을 갱신할 수 있습니다(`timeout_seconds`, 기본 `3600`).                                   |
| Daytona        | 보관된 샌드박스도 네이티브 중지·시작을 지원합니다.                       | 보장하지 않음 | 자동 삭제를 꺼야 하며 조직이 강제하는 고정 TTL이 없어야 합니다.                                             |
| Modal          | 중지 시 파일시스템 스냅샷을 만들고 `start()`에서 새 샌드박스를 만듭니다. | 아니요        | 실행 TTL은 최대 24시간입니다. 스냅샷은 만료되지 않으며 재개하거나 제거할 때 정리합니다.                     |
| Vercel Sandbox | 이름을 지정한 샌드박스는 네이티브 중지·재개 시 디스크를 보존합니다.      | 아니요        | 전체 한도까지 세션 타임아웃을 갱신할 수 있으며 중지 스냅샷은 만료되지 않습니다.                             |
| Fly.io Sprites | 명시적 `stop()`이 없습니다. 유휴 Sprites는 자동으로 잠들고 깨어납니다.   | 보장하지 않음 | 영속 디스크는 절전 후에도 남습니다. 작업이 끝나면 명시적으로 제거합니다.                                    |
| boxd           | 네이티브 최대 절전 및 복귀 시 디스크와 RAM을 보존합니다.                 | 예            | 강제 만료는 없습니다. `auto_hibernate_timeout_seconds`를 설정하면 명시적으로 `start()`할 때까지 중지합니다. |
| kosa8          | 네이티브 절전과 복귀 시 디스크와 메모리를 보존합니다.                    | 예            | 유휴 절전은 꺼져 있습니다. `ttl_seconds`를 설정하면 만료 시 샌드박스를 삭제합니다.                          |

### E2B 런타임

사용자 정의 빌드 없이 네이티브 파일·셸(`/home/user`, `/usr/bin/python3`)을 쓰려면 `template: "base"`를 사용하세요. 자동으로 리소스를 정리하는 예제를 실행하려면 `cd examples/environment-provider && uv run python -m a13n_environment_example.e2b`를 사용합니다.

```python
import os
from a13n_service.providers.environments.e2b.definition import E2B

recipe = {"template": "base", "timeout_seconds": 300}
async with await E2B.open_provider(
    configuration={"domain": "e2b.dev"}, credential={"api_key": os.environ["E2B_API_KEY"]}
) as provider:
    state = await provider.create(recipe, environment_id="env-example", operation_id="op-create")
    await state_store.publish(environment_key, state)
    connector = E2B.execution.execution_connector(
        E2B.execution_environment(recipe),
        credential={"api_key": os.environ["E2B_API_KEY"]},
        environment_id="env-example",
        state=state,
    )
result = await executable.run("Inspect the sandbox", environment=PreparedSource(connector))
```

네이티브 E2B의 관찰 버퍼는 샌드박스 TTL과 별도로 제한됩니다(`max_active_observations=128`, `max_observation_bytes=1 MiB`, `max_retained_output_bytes=128 MiB`, `request_timeout_seconds=30`). 데스크톱 없는 헤드리스 Envd에는 glibc 2.39 이상 템플릿(Debian 13 / Ubuntu 24.04 이상)과 `{"template": "your-base", "execution": "envd_http", "preparation": "headless", "timeout_seconds": 1200}`(`>= 960`초)을 사용하세요.

### E2B 데스크톱 준비

Service에서 **자동 데스크톱**(`{"template": "auto", "execution": "envd_http", "desktop": true, "desktop_assistance": true}`)을 활성화하면 비공개 데스크톱 템플릿을 자동으로 빌드하고 재사용합니다. Linux `amd64` Envd 바이너리로 사용자 정의 템플릿을 만들 수도 있습니다.

```bash
cd examples/environment-provider && uv sync --locked
uv run python desktop_template.py my-envd-desktop --binary /absolute/path/to/linux-amd64/a13n-envd
```

파일, 셸, [Computer Use 작업](../a13n-envd/computer-use.md)은 `/workspace`에서 EIP로 실행됩니다. 데스크톱 감독 프로세스는 사용자의 보기·제어 권한을 관리하고 이를 철회할 수 있게 합니다.

### Daytona

Daytona에서 조직 기본 리전을 설정하고 Sandbox와 Snapshot 권한이 있는 API 키를 공급하세요. `snapshot: "auto"`(2 vCPU, 4 GiB RAM, 10 GiB 디스크)로 헤드리스 또는 데스크톱 Envd를 자동으로 준비합니다. 런타임 전용 키를 쓸 때는 사용자 정의 스냅샷을 미리 빌드할 수 있습니다.

```bash
uv run --with daytona==0.225.0 python examples/environment-provider/daytona_desktop_snapshot.py \
  my-envd --region us --binary /absolute/path/to/linux-amd64/a13n-envd
```

에이전트 작업은 `/workspace`에서 포트 `8888`의 EIP를 사용합니다. 사람의 데스크톱 지원은 포트 `6081`의 유효 기간이 짧은 서명된 경로를 사용합니다.

### Modal

`token_id`와 `token_secret`을 공급하고 `image`는 설정하지 않거나 `"auto"`로 지정합니다. 헤드리스는 `desktop=false`, Computer Use와 사람의 지원을 함께 사용하려면 `desktop=true`(2 CPU / 4096 MiB)로 설정합니다. Modal과 Daytona의 자동 빌드는 다이제스트가 고정된 선택적 `base_image`도 받습니다(glibc >= 2.39, 미사용 UID/GID 1000). 사용자 정의 이미지를 미리 설치된 구성으로 빌드하려면 다음과 같이 하세요.

```sh
uv run --locked python examples/environment-provider/modal_desktop_image.py \
  --app a13n-sandbox-dev --binary /path/to/linux-amd64/a13n-envd
```

생성된 `"image": "im-..."`을 `"envd_management": "preinstalled"`, `"startup_command": ["a13n-sandbox-entrypoint", "a13n-sandbox-desktop", "a13n-envd", "supervise"]`와 함께 지정합니다. EIP는 `/workspace`(UID/GID 1000)에서 TLS 포트 `8888`로 동작하며 뷰어 포트 `6081`과는 별개입니다.

### Vercel Sandbox

네이티브 파일·셸에는 `execution: "native"`(`/vercel/sandbox`)를 사용하세요. `/workspace`(UID/GID 1001)에 Envd를 준비하려면 `{"execution": "envd_http", "snapshot": "auto", "desktop": false, "timeout_seconds": 2700}`을 사용합니다. Computer Use와 사람의 접근이 필요하면 `desktop: true`를 설정합니다. `uv run --locked python examples/environment-provider/vercel_desktop_snapshot.py --binary /path/to/linux-amd64/a13n-envd`로 사용자 정의 스냅샷을 미리 빌드한 뒤 `"envd_management": "preinstalled"`와 백그라운드 `startup_command`를 전달할 수도 있습니다.

### Fly.io Sprites

Sprites는 네이티브 실행 시 기본적으로 `/home/sprite`를 사용합니다. `execution="envd_http"`(`desktop=false`)이면 헤드리스 Envd를 설치합니다. [자동 Sprites 데스크톱](../a13n-service/computer-use.md#automatic-sprites-desktops)을 쓰려면 Service에서 데스크톱을 켜세요. Sprites는 유휴 시 자동으로 잠들고 실행할 때 깨어납니다. `stop()`은 호출하지 마세요.

### boxd

실행 환경마다 `/home/boxd`를 작업 경로로 사용하는 격리된 [boxd](https://boxd.sh?ref=agent-foundation) VM을 프로비저닝합니다(`pip install a13n-harness[boxd]`, API 키 생성은 `boxd auth keys create <name>`). `stop()`은 디스크, 메모리, 프로세스를 최대 절전 상태로 저장하고 `start()`는 머신을 깨웁니다.

### kosa8

[kosa8](https://kosa8.com) 대시보드에서 샌드박스를 실행할 조직의 API 키를 생성하세요. 제공자는 추가 의존성 없이 kosa8 Cloud REST API를 사용합니다. 실행 환경마다 루트 기본 경로가 `/workspace`인 microVM을 사용합니다. 새 인스턴스의 배치 위치를 고르려면 레시피의 `region`을 `us` 또는 `us-ash1`로 설정하고, 조직 기본값을 쓰려면 생략합니다.

`size`는 `2x4`, `4x8`, `8x16`, `16x32`(vCPU × GiB) 중에서 선택합니다. `image`를 생략하면 `python3`를 포함하는 해당 크기의 `universal-<size>` Ubuntu 템플릿을 사용합니다. 사용자 정의 이미지에는 이미지 안의 `python`과 `shell` 실행 파일을 지정합니다. 준비 상태 검사는 지정한 Python을 확인합니다. `disk_gb`와 `docker: true`에는 명시적인 이미지가 필요하며, Docker를 사용하려면 이미지에 `dockerd`도 있어야 합니다.

`stop()`은 메모리, 디스크, 프로세스를 보존한 채 샌드박스를 절전 상태로 전환하고 `start()`는 깨웁니다. 유휴 절전은 비활성화돼 있습니다. 새 실행 연결은 절전 상태인 샌드박스를 거부하지만, 연결을 연 뒤 샌드박스가 잠들었다면 이미 열린 연결의 파일이나 셸 호출로 깨울 수 있습니다. kosa8이 지정한 초가 지나면 샌드박스를 삭제하도록 `ttl_seconds`를 설정할 수 있으며 Service는 이 값을 갱신하지 않습니다.

### 내장 애플리케이션 설정

Python 내장 호스트에서는 `select_builtin_environment_providers`와 영속 저장한 `EnvironmentState`를 사용해 직접 연결합니다.

```python
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers

(DAYTONA,) = select_builtin_environment_providers(("daytona",))
connector = DAYTONA.execution_connector(
    {"snapshot": "my-envd"},
    configuration={"organization_id": "your-organization"},
    credential={"api_key": api_key},
    environment_id="env-workspace",
    state=saved_state,
)
async with await connector.open() as execution:
    assert execution.operations.files is not None
    listing = await execution.operations.files.list("/", max_results=20)
```

### 클라우드 검증

기본으로 오프라인 어댑터 단위 테스트를 실행합니다. 제공자 범위의 자격 증명을 갖춰 실제 클라우드 검사를 선택적으로 수행할 수 있습니다. 검사는 과금되는 샌드박스를 할당한 뒤 정리합니다.

```sh
A13N_TEST_CLOUD_PROVIDERS=daytona make test \
  PYTHON_TEST_DIRS=packages/a13n-service/tests/environment_providers/test_cloud_live.py
```

제공자 SDK 문서: [E2B](https://e2b.dev/docs), [Daytona](https://www.daytona.io/docs/en/python-sdk/async/async-sandbox/), [Modal](https://modal.com/docs/guide/sandbox-snapshots), [Vercel Sandbox](https://github.com/vercel/sandbox), [Sprites](https://docs.sprites.dev/api/dev-latest/exec/), [boxd](https://docs.boxd.sh/reference/python-sdk?ref=agent-foundation), [kosa8](https://docs.kosa8.com/guides/cloud/).
