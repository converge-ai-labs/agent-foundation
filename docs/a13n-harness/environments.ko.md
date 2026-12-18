---
title: 실행 환경
description: Harness 실행에 샌드박스 워크스페이스를 마운트하고, 파일과 셸의 권한 상한을 적용하고, 로컬 및 클라우드 대상에서 백그라운드 프로세스를 관리합니다.
---

`DynamicEnvironmentCapability`는 호스트가 제공하는 `EnvironmentSource`를 통해 에이전트에 파일과 셸 도구를 제공하며, 필요에 따라 데스크톱 도구도 제공합니다. Harness는 각 소스를 처음 사용할 때 열고 마운트별 권한 상한을 적용합니다. 실행을 닫을 때는 실행 리소스와의 연결을 해제하며, 실행 대상 자체의 생성과 삭제는 호스트가 담당합니다.

## 소스 제공하기

`EnvironmentSource`를 구현합니다. `async def ensure_ready()`에서 `EnvironmentConnector`를 반환하고, 구현한 소스를 `run(environment=...)`에 전달합니다.

```python title="environment_demo.py"
import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration
from a13n_harness.environment.execution import EnvironmentConnector
from a13n_harness.environment.models import EnvironmentDescriptor, EnvironmentState
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL
from pydantic_ai.models.test import TestModel


@dataclass(frozen=True)
class PreparedSource:
    connector: EnvironmentConnector

    @property
    def provider_key(self) -> str:
        return self.connector.provider_key

    @property
    def environment_id(self) -> str:
        return self.connector.environment_id

    @property
    def descriptor(self) -> EnvironmentDescriptor:
        return self.connector.descriptor

    @property
    def state(self) -> EnvironmentState | None:
        return self.connector.state

    async def ensure_ready(self) -> EnvironmentConnector:
        return self.connector


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=TestModel(),
        capabilities=(DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),),
    )
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        (root / "message.txt").write_text("Hello from the workspace.\n", encoding="utf-8")
        connector = DIRECT_LOCAL.execution_connector(
            {"root": {"path": str(root)}}, environment_id="env-workspace"
        )
        result = await executable.run("Read message.txt.", environment=PreparedSource(connector))
        print(result.output_or_raise())


asyncio.run(main())
```

## 마운트, 경로, 권한 상한

`environment=source`를 전달하면 소스가 `/workspace`에 마운트됩니다. 여러 디렉터리를 함께 사용하고 허용할 작업을 제한하려면 `EnvironmentMount`를 포함한 매핑을 `environments=`에 전달합니다.

```python
from a13n_harness import EnvironmentMount
from a13n_harness.environment import FILE_READ_ACTIONS, EnvironmentPermissionSet

result = await executable.run(
    "Build output from reference data",
    environments={
        "build": build_source,
        "data": EnvironmentMount(
            data_source,
            permission_ceiling=EnvironmentPermissionSet(operations=FILE_READ_ACTIONS),
            working_directory="/reference",
        ),
    },
    default_environment="build",
)
```

- **마운트 라우팅:** 기본 마운트는 `/workspace`에 연결합니다. 이름이 있는 마운트는 `/environment/{name}`에 연결하며, `mount_path`로 경로를 바꿀 수 있습니다.
- **기본 제공 권한 집합:** `FILE_READ_ACTIONS`는 `view`, `ls`, `glob`, `grep`을 허용합니다. `FILE_ACTIONS`는 여기에 `write`, `edit`, `multi_edit`, `mkdir`, `move`, `copy`, `delete`를 추가합니다. 기본값인 `FILE_EXECUTION_ACTIONS`는 `shell_exec`와 프로세스 제어까지 포함합니다. 데스크톱 도구를 사용하려면 `COMPUTER_ACTIONS`를 명시적으로 활성화합니다.
- **OS 격리 경계:** 권한 상한은 모델이 호출할 수 있는 실행 환경 작업을 제한합니다. OS 수준 샌드박스는 선택한 백엔드([Envd 격리](../a13n-envd/isolation.md), Docker 또는 [클라우드 샌드박스](../environments/index.md))에서 제공합니다.

## 셸 프로세스 제어와 상태 소유권

- **포그라운드 및 백그라운드 셸:** `shell_exec`는 `ToolExecutionConfig.foreground_wait_seconds`(기본값 5초)까지 기다립니다. 그 안에 완료하면 출력을 반환하고, 계속 실행 중이면 프로세스 핸들을 반환합니다. 호스트가 `ToolExecutionRuntime`을 제공하면 `exec-*`, 실행 내부에서만 관리하면 `process-*` 핸들이 반환됩니다. 에이전트는 이후 `shell_info`, `shell_wait`(명시적인 `next_offset` 사용), `shell_input`, `shell_signal`로 프로세스를 확인하고 제어합니다.
- **호스트 상태 수명 주기:** 커넥터를 반환하기 전에 기준이 되는 `EnvironmentState`를 호스트 저장소에 저장합니다. 자세한 내용은 [수명 주기와 상태](../environments/lifecycle.md)를 참고합니다. 실행을 닫아도 대상 컨테이너나 디렉터리는 그대로 유지됩니다.
