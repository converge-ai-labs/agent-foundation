---
title: Environments 빠른 시작
sidebarTitle: 빠른 시작
description: Python에서 Direct Local 워크스페이스를 열고, 통합 EnvironmentExecution 인터페이스로 파일을 읽고 쓰며, 정해진 시점에 리소스를 정리합니다.
---

이 예제에서는 Direct Local로 임시 디렉터리를 다룹니다. Python 3.13과 `uv`만 있으면 됩니다. 모델, 데몬, Docker 설치, 클라우드 계정은 필요하지 않습니다.

## 체크아웃에서 설치하기

저장소를 복제하고 잠금 파일에 따라 Harness를 설치합니다. 이미 체크아웃한 저장소가 있다면 루트에서 마지막 명령만 실행하세요.

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-harness
```

실행 API는 `a13n-harness`에 포함됩니다. 벤더 SDK가 필요한 경우 선택 의존성인 `docker`, `e2b`, `modal` extras로 설치할 수 있습니다. 이 로컬 예제에는 해당 SDK가 필요하지 않습니다.

## 파일 읽기와 쓰기 예제 실행하기

1. 다음 프로그램을 저장소 루트에 `environment_example.py`로 저장합니다.
2. `uv run python environment_example.py`를 실행합니다.
3. `Hello from Environment`를 출력하고 정상 종료하는지 확인합니다.

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL


async def main() -> None:
    with TemporaryDirectory(prefix="a13n-workspace-") as temporary:
        workspace = Path(temporary).resolve()
        connector = DIRECT_LOCAL.execution_connector(
            {"root": {"path": str(workspace)}},
            environment_id="env-example",
        )
        async with await connector.open() as execution:
            files = execution.operations.files
            assert files is not None
            await files.write_text("/hello.txt", "Hello from Environment", mode="upsert")
            assert (await files.read_text("/hello.txt")).text == "Hello from Environment"
            print("Hello from Environment")
        assert (workspace / "hello.txt").is_file()
        assert connector.state is None


asyncio.run(main())
```

프로그램은 다음 세 단계로 동작합니다.

1. `TemporaryDirectory`가 호스트 디렉터리를 만듭니다. 커넥터는 I/O를 수행하지 않고 대상 디렉터리를 가리킵니다.
2. `await connector.open()`으로 사용 준비가 끝난 실행을 엽니다. 실행의 파일 연산자는 논리 경로 `/hello.txt`를 `workspace / "hello.txt"`로 매핑합니다.
3. 비동기 컨텍스트를 벗어나면 실행이 닫힙니다. 그다음 `assert` 문에서 파일이 남아 있는지 확인하고, 바깥쪽 `TemporaryDirectory` 블록을 벗어나면 파일이 삭제됩니다.

Direct Local은 호스트 OS 계정으로 실행되며 논리 경로를 워크스페이스 디렉터리에 매핑합니다. OS 수준의 샌드박스 격리가 필요하면 [백엔드 선택](index.md#choose-a-backend)을 참고하세요.

## Harness에서 커넥터 사용하기

에이전트가 이 워크스페이스에 접근하도록 하려면 [Harness 소스 전체 예제](../a13n-harness/environments.md#supply-a-source)를 참고하세요. 예제에서는 호스트가 소유하는 `PreparedSource`를 제공하고, 파일 도구를 사용할 수 있도록 `DynamicEnvironmentCapability`를 활성화합니다.

이 객체를 이미 정의한 비동기 애플리케이션에서는 실행(Run)에 소스를 전달합니다.

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

실행이 끝날 때까지 대상 디렉터리를 유지하세요. 위 프로그램에서는 `TemporaryDirectory` 블록 안에서 에이전트를 실행하면 됩니다. Harness는 워크스페이스에 처음 접근할 때 새 실행 핸들을 열고, 실행(Run)이 끝나면 핸들을 닫습니다. 이때 모델이 호출할 수 있는 도구는 활성화한 기능이 제공합니다.

다음으로 파일 API는 [작업](operations.md), 대상 재사용은 [수명 주기와 상태](lifecycle.md), 전체 에이전트 워크플로는 [Harness 통합](../a13n-harness/environments.md)을 참고하세요.
