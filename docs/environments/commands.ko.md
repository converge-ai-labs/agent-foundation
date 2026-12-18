---
title: 명령 실행과 프로세스 관찰
sidebarTitle: 명령과 프로세스
description: 일회성 셸 명령을 실행하거나 백그라운드 프로세스를 시작하고, 출력을 소비하지 않는 페이지 조회, stdin 스트리밍, 시그널 제어를 사용합니다.
---

출력 한도가 있는 포그라운드 결과가 필요하면 `environment.operations.shell`을 선택하세요. 여러 호출에 걸쳐 명령을 관찰하거나 제어하려면 `environment.operations.processes`를 사용합니다. 이 페이지에서는 타입이 지정된 제공자 API를 사용합니다. `shell_exec`, `shell_wait` 같은 Harness 도구에는 각각 별도의 시그니처가 있습니다.

Direct Local 명령을 실행하기 전에 실행 파일을 허용하거나 셸 프로필을 설정하세요. 파일 작업 전용 빠른 시작 설정은 명령이 비활성화돼 있습니다. 명령은 호스트 사용자 계정으로 실행하며 매핑한 디렉터리를 작업 루트로 삼습니다. OS 수준의 샌드박스가 필요하면 Local Envd나 Docker를 사용하세요.

## 설정한 실행 파일 실행

Python 환경에 `a13n-harness`를 설치한 상태에서 다음과 같이 진행합니다.

1. 다음 프로그램을 `command_example.py`로 저장합니다.
2. `python command_example.py`를 실행합니다.
3. `hello from command`가 출력되고 정상 종료하는지 확인합니다. 프로그램은 종료 코드와 캡처한 stdout을 모두 검사합니다.

프로그램은 경로를 확인한 Python 실행 파일을 허용하고 임시 디렉터리를 `/`에 매핑한 뒤 실행 범위를 하나 엽니다. 에이전트, 네트워크, 컨테이너, 모델 계정 없이 로컬에서 실행합니다.

```python
import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.retention import EnvironmentOutputPolicy


async def main() -> None:
    (direct_local,) = select_builtin_environment_providers(("direct_local",))
    with TemporaryDirectory(prefix="a13n-command-") as temporary:
        executable = str(Path(sys.executable).resolve())
        connector = direct_local.execution_connector(
            {
                "root": {"path": str(Path(temporary).resolve())},
                "allowed_executables": [executable],
            },
            environment_id="command-example",
        )
        async with await connector.open() as environment:
            shell = environment.operations.shell
            if shell is None:
                raise RuntimeError("Shell operations are unavailable")
            result = await shell.exec(
                CommandRequest(
                    command=ArgvCommand(
                        executable=executable,
                        arguments=("-c", "print('hello from command')"),
                    ),
                    cwd="/",
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=4096,
                        max_output_bytes=4096,
                        overflow="fail",
                    ),
                )
            )
            assert result.status.exit_code == 0
            assert result.output.stdout.inline == b"hello from command\n"
            print(result.output.stdout.inline.decode(), end="")


asyncio.run(main())
```

자체 프로그램에서도 예제와 마찬가지로 실행 파일을 허용하고 작업 경로를 선택한 다음 유한한 출력 정책을 지정하세요. `ArgvCommand`는 셸 파싱 없이 인수 튜플을 그대로 전달합니다. 파이프 같은 셸 구문을 사용하려면 셸 프로필을 구성하고 해당 ID를 `ShellCommand(profile_id=..., script=..., login=...)`에 전달합니다.

## 명령 요청 필드

| 필드              | 기본값 및 의미                                                                                                  |
| ----------------- | --------------------------------------------------------------------------------------------------------------- |
| `command`         | 필수입니다. `ArgvCommand` 또는 `ShellCommand`를 지정합니다.                                                     |
| `cwd`             | 이 실행 환경 안의 논리적 작업 경로입니다. 선택 사항입니다.                                                      |
| `environment`     | `CommandEnvironment(set={}, unset=())`. 변경은 제공자 정책에 따라 검사합니다.                                   |
| `network`         | 기본값은 `configured`입니다. `deny`는 네트워크 차단을 요청하며, 이를 적용할 수 없는 제공자는 명령을 거부합니다. |
| `limits`          | `CommandLimits()`에 경과 시간, stdin 바이트 수, 프로세스 수, 메모리, CPU 시간의 선택적 한도를 지정합니다.       |
| `initial_stdin`   | 시작 시 전달할 선택적 바이트입니다.                                                                             |
| `keep_stdin_open` | 기본값은 False입니다. 시작 후 stdin에 쓸 경우 true를 선택합니다.                                                |
| `output_policy`   | 유한한 인라인·전체 한도와 초과 처리 정책이 필요합니다.                                                          |

나중에 입력을 쓰려면 시작 전에 `keep_stdin_open=True`로 설정하세요. 제공자가 지원하는 한도만 요청할 수 있으며, 지원하지 않는 요청은 발송 전에 실패합니다. 예를 들어 E2B는 요청 타임아웃과 샌드박스 TTL은 지원하지만 개별 명령의 경과 시간 제한은 거부합니다. 해당하는 수치 한도는 양수이며 유한해야 합니다.

요청 값은 공통 한도를 지켜야 합니다. 환경 변수 키는 비어 있으면 안 되고 설정과 해제 전체에서 고유해야 하며 NUL이나 `=`를 포함할 수 없습니다. 값에도 NUL을 넣을 수 없습니다. 요청 한 건에 환경 변수 항목을 최대 1,024개까지 포함할 수 있습니다. 명령을 구성하는 각 값은 비어 있거나 NUL을 포함하면 안 되며, 최대 1,025개와 인코딩한 바이트 1 MiB까지 허용합니다. 제공자 정책에 따라 한도가 더 낮아질 수 있습니다.

## 프로세스 시작, 확인, 대기, 해제

오래 실행하는 명령은 실행을 열고 선택적 `processes` 인터페이스를 가져와 처리하세요.

1. `start(request)`를 한 번 호출하고 반환된 핸들을 보관합니다.
2. 핸들로 출력을 읽고 상태를 확인합니다. 완료 여부를 관찰해야 한다면 시간 한도가 있는 `wait`를 사용합니다.
3. 애플리케이션에서 명령을 중지해야 하면 지원하는 시그널 또는 `kill`을 명시적으로 사용합니다.
4. 작업이 끝나면 관찰을 해제합니다. `release`는 출력 관찰만 분리하며 백그라운드 프로세스는 계속 실행할 수 있습니다.

실행이 제공한다고 명시한 작업만 선택합니다.

| 메서드                                               | 동작                                                                                                                                        |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| `start(request)`                                     | 바인딩한 프로세스 핸들과 접수 정보를 담은 `ProcessStartResult`를 반환합니다.                                                                |
| `list(limit=...)`                                    | 지원하는 제공자에서 정해진 한도 안에서 검색합니다. 출력에 연결하지는 않습니다.                                                              |
| `rebind(identity, output_policy=...)`                | 지원하는 경우 보관된 적격 네이티브 프로세스에 명시적으로 연결합니다.                                                                        |
| `inspect(handle)`                                    | 현재 상태와 사용 가능한 메타데이터를 읽습니다.                                                                                              |
| `wait(handle, condition=..., timeout_seconds=...)`   | `initial_terminal` 또는 `tree_cleaned`가 될 때까지 최대 `timeout_seconds` 동안 기다립니다. 대기 시간이 초과돼도 프로세스는 계속 실행됩니다. |
| `read_output(handle, ..., policy=...)`               | 명시적인 커서나 오프셋으로 stdout/stderr를 한도 내에서 관찰합니다.                                                                          |
| `write_stdin(handle, data, close_after_write=False)` | 바이트를 쓰고 수락한 바이트 수와 입력 상태를 보고합니다.                                                                                    |
| `close_stdin(handle)`                                | 출력을 읽지 않고 입력을 닫습니다.                                                                                                           |
| `signal(handle, "interrupt" or "terminate")`         | 지원되는 협력적 제어 시그널을 보냅니다.                                                                                                     |
| `kill(handle)`                                       | 별도의 강제 제어 작업을 실행합니다.                                                                                                         |
| `release(handle)`                                    | 프로세스는 실행 상태로 두고 출력 관찰을 분리합니다.                                                                                         |

명령 종료, 출력 완료, 프로세스 트리 정리는 각각 따로 확인하세요. `initial_terminal`은 명령의 종료 상태를 관찰하며 트리 정리는 남아 있을 수 있습니다. 제공되는 경우 단계, 종료 사유, 종료 코드 또는 시그널, 타임스탬프, 정리 결과를 확인합니다. 상태가 `missing`이나 `unknown`이면 명령을 다시 시작할지 결정하기 전에 대상 실행 환경을 확인하세요.

제공자가 반환한 핸들을 그대로 사용하세요. `ProcessIdentity`는 제공자, 실행 환경, 세대, 네이티브 프로세스를 식별합니다. 접근 가능 여부는 현재 실행에 달려 있습니다. `list`, `rebind`는 제공한다고 명시된 경우에만 사용하고 Harness 실행 로컬 프로세스 참조를 제공자 호출에 전달하지 마세요.

## 보관된 출력 읽기

시작 전에 `EnvironmentOutputPolicy`를 지정합니다. `max_inline_bytes`, `max_output_bytes`는 양수이고 인라인 한도는 전체 한도 이하여야 합니다. `overflow="fail"`, `"truncate"`, `"retain"` 중 하나를 지정하세요. 이 정책은 실행 환경 작업용입니다. `ToolOutputPolicy`에는 `spill` 등 다른 초과 처리 값이 있습니다.

프로세스 출력은 크기를 제한한 페이지로 읽습니다.

1. stdout과 stderr 각각의 커서 또는 시작 오프셋과 정책을 `read_output()`에 전달하세요. 출력이 나올 때까지 기다려야 한다면 `wait_seconds`를 설정합니다. 기본값은 0입니다.
2. 반환된 각 조각을 `start_offset` 위치에 놓고 해당 스트림의 다음 커서를 저장합니다. 읽을 때 바이트가 소비되지 않으므로 같은 범위를 다시 읽어도 안전합니다.
3. 전체 스트림이 보관됐는지 확인하려면 `read_output()`의 `available_start`, `available_end`, 캡처 종류, 범위, 출처, 누락·생성 수, 완료 플래그를 검사하세요.

보관된 출력 참조를 읽거나 해제할 때는 별도 `outputs` 인터페이스를 사용합니다. 프로세스 핸들, 출력 참조, 출력 커서는 별개의 값이므로 각각을 소유한 API에 전달하세요. 일반 `shell.exec`는 크기가 제한된 인라인 출력을 돌려주며 반환 전에 자체 보관 리소스를 해제합니다.

SDK 텍스트 관찰은 생성된 전체 바이트 수를 알 수 없거나 기록에 공백이 있을 수 있습니다. 더 기다려도 버린 바이트를 복구하거나 관찰 예산을 초기화할 수 없습니다. 예산을 넘는 전체 출력이 필요하다면 보존 정책을 명시해 애플리케이션 로그 파일을 쓰세요. 연결이 끊겼거나 관찰 정보가 누락됐다면 명령을 다시 실행하기 전에 결과를 확인합니다.

## 포트 및 생명주기

서비스가 수신을 시작할 때까지 기다리려면 실행이 제공하는 선택적 `ports` 인터페이스를 사용합니다. 한 번 관찰하려면 `inspect(PortTarget(...))`, 시간 한도를 두고 대기하려면 `wait(target, desired="listening" or "not_listening", timeout_seconds=...)`을 호출하세요. `PortTarget`은 1~65,535번 포트와 주소 선택을 받습니다. 기본값은 `loopback`이며, 지원하는 경우 `any`를 지정할 수 있습니다.

Envd는 포트 관찰을 제공합니다. Direct Local도 `allowed_ports`가 비어 있지 않으면 파일 전용 실행까지 포함해 포트 관찰을 활성화합니다. Direct Local은 `127.0.0.1`에서 허용 목록에 있는 포트만 확인하고 `address="any"`를 거부합니다. 포트 관찰로 서비스가 노출되거나 공개 터널이 생성되지는 않습니다.

사용한 실행 범위는 닫아 주세요. 닫기는 소유한 리소스를 해제하되 기반 대상을 중지하거나 제거하지 않습니다. 프로세스가 남는지는 백엔드에 따라 달라집니다. [생명주기 복구](lifecycle.md)와 명령 재실행은 별도로 다루세요.
