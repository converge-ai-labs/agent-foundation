---
title: Python EIP 클라이언트
description: Python의 a13n-envd-client로 Envd 디바이스에 연결하고 EIP 세션을 설정하며 파일 및 프로세스 출력을 스트리밍하고 생성된 RPC 메서드를 호출합니다.
---

실행 환경 제공자나 그 밖의 신뢰할 수 있는 EIP 연동을 구현할 때 `a13n-envd-client`를 사용합니다. 이 클라이언트는 디바이스 연결, 세션 범위, 프로토콜 작업을 처리합니다. 에이전트 애플리케이션에서는 이러한 작업을 Harness에 연결해 주는 [실행 환경 제공자](../environments/index.md)부터 확인하세요.

호스트는 Envd를 설치하고 시작하며 자격 증명을 제공하고 대상의 상태를 보존합니다. 역방향 WebSocket을 사용하면 호스트가 연결을 받아 인증하는 일도 맡습니다. 전송 연결을 사용할 수 있게 되면 저수준 클라이언트가 이어받습니다.

## 설치

Python 3.13 이상을 사용합니다.

```console
uv add a13n-envd-client
```

커스텀 이미지와 원격 엔드포인트에서는 클라이언트와 네이티브 데몬의 릴리스를 맞춥니다. 소스 예제를 실행할 때는 저장소의 잠금 파일과 일치하는 소스 데몬을 사용합니다.

초기화할 때 클라이언트와 데몬은 각자 지원하는 기능을 교환합니다. 상호 운용성은 통신 스키마와 데몬이 알리는 메서드에 따라 결정됩니다. 클라이언트는 생성된 Python 네임스페이스 `eip.v1`과 바이너리 데이터 프레임 프로필 `1`을 사용합니다. EIP `1.0`은 소스 스키마를 식별하는 값이며, 클라이언트와 데몬은 이 값을 협상하거나 비교하지 않습니다. Linux에서 `sandbox.mode: filesystem`을 사용하려면 대상이 Landlock ABI 3 이상을 지원해야 합니다.

## 실행 중인 HTTP 데몬에 연결

HTTP 데몬을 시작한 뒤 `ENVD_ENDPOINT`에는 데몬의 루트 오리진(예: `https://sandbox.example:8080`, 클라이언트가 `/eip/control`을 자동으로 붙임), `ENVD_CREDENTIAL`에는 호스트가 발급한 자격 증명, `ENVD_DEVICE_ID`에는 예상 디바이스 ID를 설정합니다. 그런 다음 아래 코드를 실행합니다.

```python
import asyncio
import os

from a13n_envd_client import EIPDeviceConnection, HttpTransport
from a13n_envd_client.eip.v1 import SessionConfiguration


async def main() -> None:
    transport = HttpTransport(
        endpoint=os.environ["ENVD_ENDPOINT"],
        credential=os.environ["ENVD_CREDENTIAL"],
    )
    device = await EIPDeviceConnection.initialize(
        transport, expected_device_id=os.environ["ENVD_DEVICE_ID"],
    )
    async with device:
        info = await device.describe()  # Discovery does not open a Session.
        print(info.device_id, info.default_working_directory)
        async with await device.open_session(
            configuration=SessionConfiguration(
                working_directory=info.default_working_directory,
            ),
            required_methods=("file.read_text",),
        ) as session:
            print(session.session_id, session.descriptor.working_directory)



if __name__ == "__main__":
    asyncio.run(main())
```

예제는 디바이스를 초기화한 뒤 기본 디렉터리를 조회하고 해당 위치에서 세션을 엽니다. 초기화는 세션을 열지 않고 ID를 검증하고 디바이스 디스크립터를 읽습니다. `open_session()`은 작업 디렉터리가 고정된 독립 범위를 만들고 준비 상태를 확인한 뒤 반환합니다.

내부 컨텍스트를 벗어나면 해당 세션이 닫힙니다. 디바이스 컨텍스트를 벗어나면 그 컨텍스트가 소유한 세션과 전송 연결이 닫힙니다. 외부 데몬과 디바이스 파일은 이를 소유한 호스트에서 계속 사용할 수 있습니다.

## 전송 방식 선택

호스트에서 준비한 전송 방식을 선택합니다.

| 전송 방식                                     | 전달할 값                                                        | 소유권과 제약                                                                            |
| --------------------------------------------- | ---------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `StdioTransport(reader, writer, process=...)` | 부모가 소유한 asyncio 스트림                                     | 신뢰할 수 있는 파이프에서 EIP 제어 프레임과 바이너리 프레임을 다중화합니다.              |
| `StdioTransport.from_process(process)`        | stdin과 stdout을 파이프로 연결한 실행 중인 asyncio 하위 프로세스 | 시작 정책, 필수 런타임 디렉터리, stderr 비우기, 격리는 호스트가 담당합니다.              |
| `HttpTransport(endpoint, credential, ...)`    | 데몬 기본 URL과 연결 자격 증명                                   | 인증된 요청과 원시 전송 스트림을 사용하며 클라이언트가 내부 HTTP 연결 풀을 소유합니다.   |
| `AcceptedWebSocketTransport(connection, ...)` | 이미 수락하고 인증한 `WebSocketConnection`                       | `eip.v1` 협상이 필요합니다. 수신 대기, 연결 요청, 업그레이드 인증은 호출자가 담당합니다. |

HTTP와 stdio에서 제어 요청과 응답은 기본적으로 각각 16 MiB로 제한됩니다(`max_request_bytes` 및 `max_response_bytes`). `AcceptedWebSocketTransport`는 각각 1 MiB가 기본값입니다. 세 가지 전송 방식에서 `max_transfer_frame_bytes`의 기본값은 모두 1 MiB입니다. 양수를 지정하며, 협상 과정에서 디스크립터에 명시한 한도까지 낮아질 수 있습니다. 메서드 사용 가능 여부는 별도로 확인합니다.

### HTTP 옵션

| 옵션                                      | 기본값                | 의미                                                                                                  |
| ----------------------------------------- | --------------------- | ----------------------------------------------------------------------------------------------------- |
| `verify`                                  | `True`                | TLS 검증. SSL 컨텍스트 또는 CA 경로를 지원하며 `False`를 명시하면 인증서와 호스트 이름 검증을 끕니다. |
| `request_timeout`                         | `30.0`초              | 연결 및 요청 제한 시간. 제어 응답을 기다리는 시간에는 작업 제한 시간도 반영합니다.                    |
| `allow_plaintext_private_link`            | `False`               | 제공자가 지원하는 사설 링크의 평문 HTTP를 명시적으로 허용합니다.                                      |
| `max_request_bytes`, `max_response_bytes` | 각각 `16777216`바이트 | 제어 요청 및 응답의 크기 한도                                                                         |
| `max_transfer_frame_bytes`                | `1048576`바이트       | 전송 프레임 크기 한도                                                                                 |

HTTPS 연결은 `httpx2`를 통해 `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`와 각각의 소문자 변형을 따릅니다. 배포 운영자의 프록시는 신뢰하는 라우팅 인프라로 취급합니다. 평문 루프백과 제공자가 지원하는 사설 링크는 자격 증명이 의도한 링크를 벗어나지 않도록 직접 연결합니다. 리디렉션은 비활성화되어 있습니다.

TLS는 `verify`로 설정합니다. `SSL_CERT_FILE`과 `SSL_CERT_DIR`은 이 전송 방식의 신뢰 루트 선택에 영향을 주지 않습니다. `normalize_http_endpoint()`는 연결 없이 같은 URL 정책을 검사합니다. 허용된 오리진, TLS, 자격 증명 소유권은 [원격 Envd](../environments/remote-envd.md)를 참조하세요.

직접 수락한 WebSocket을 연결하는 커스텀 어댑터는 `subprotocol`과 비동기 `send`, `recv`, `close`, `wait_closed`를 제공해야 합니다. 전송 객체에 넘기기 전에 연결을 인증합니다. 프레임워크의 연결 해제를 `EOFError` 또는 `OSError`로 변환하고 전송 객체의 `recv` 루프에 필요한 메시지를 소비하지 않도록 `wait_closed`를 구현합니다.

## 디바이스와 세션 소유권

세션을 빌려 쓰는 어댑터가 사용하는 동안 해당 `EIPDeviceConnection`을 계속 열어 둡니다. 전송 객체와 `expected_device_id`를 전달해 연결을 초기화합니다. `expected_device_id=None`은 명시적인 최초 등록에만 사용합니다. 이때 반환된 디바이스 ID를 보존하고 이후 연결에서 검증합니다.

초기화에는 클라이언트 이름과 버전, `initialization_timeout=10.0`, `request_timeout=None`, 세션당 `max_in_flight=32`도 지정할 수 있습니다. 디바이스 메서드는 탐색과 실행을 구분합니다.

- `descriptor`는 캐시된 디바이스 정보를 읽고 `describe()`는 최신 정보를 조회합니다. 둘 다 시스템 정보, 경로 형식, 기본 디렉터리, 디렉터리 탐색 가능 여부를 제공합니다.
- `metrics()`는 `device.metrics`가 제공될 때 마지막으로 캐시된 표본을 읽습니다. 이 메서드는 세션을 열거나 수집을 시작하지 않으며 첫 표본 수집이 끝나기 전에는 `sample`이 `None`입니다. [모니터링과 표본의 의미](monitoring.md#system-information-and-resource-monitoring)를 참조하세요.
- `list_directories(DirectoryListParams(...))`는 절대 경로, 오프셋, 한도, 예상 디바이스 ID 및 세대를 사용해 지정한 경로 바로 아래의 디렉터리만 나열합니다. 세션은 열지 않습니다.
- `open_session(configuration=None, required_methods=(), readiness_timeout=10.0)`은 새 세션을 만듭니다. 구성을 생략하면 빈 구성을 보내 데몬 시작 기본값을 상속합니다. `SessionConfiguration`에서 배포 권한 범위 안의 작업 디렉터리, 샌드박스, 아웃바운드 모드, 수명주기, 명령 사용 가능 여부를 선택합니다. 실제 세션 모드가 제어형이면 `configuration.egress`를 전달합니다. 상속과 차단 모드에서는 이 필드를 거부합니다. `required_methods`는 데몬이 해당 메서드를 제공하는지 확인하며 실제 권한은 실행 경계가 결정합니다.
- `attach_session(descriptor, owner_epoch=None)`은 같은 디바이스 세대에서 만료 전인 기존 세션의 소유권을 인수합니다. 기본 에포크는 저장된 디스크립터의 에포크에 1을 더한 값입니다. 복구를 수행할 주체가 여러 개인 호스트는 실행 잠금을 잡은 상태에서 더 높은 에포크를 할당하고 저장해야 합니다. 작업은 재생하지 않고 전송도 이어서 실행하지 않습니다.
- `close()`는 로컬에서 소유한 세션을 닫은 후 물리 연결을 닫습니다.

세션은 생성된 `client`, 전송, 명령, 출력, 작업 접수 기록의 네임스페이스를 소유합니다. ID, 세대, 작업 디렉터리는 바뀌지 않습니다. 모든 전송 방식에서 세션을 동시에 실행할 수 있습니다. 세션이 다르면 작업 ID가 같아도 별개의 기록을 가리킵니다.

세션 상태는 `EIPSession.describe()`와 `readiness(timeout=10.0)`으로 확인하고, 리소스 작업에는 `open_reader()`, `open_writer()`, `open_output()`, `observe_computer()`를 사용합니다. 클라이언트는 세션이 열린 동안 keepalive를 유지합니다. `close()`와 `abort()`는 다른 세션과 빌려 쓴 전송 연결을 유지합니다. `abort()`는 정해진 시간 안에 닫기를 시도하므로 결과를 알 수 없는 작업은 별도로 대조해야 합니다.

`SessionConfiguration.lifecycle`에 `SessionLifecyclePolicy(idle_timeout_ms=3600000, max_lifetime_ms=None)`을 전달해 세션 수명 중에 바꿀 수 없는 보존 정책을 선택합니다. 디바이스 기본값은 유휴 1시간, 최대 수명 제한 없음입니다. `EIPSession.detach()`는 keepalive를 멈추고 연결을 해제하며 유휴 기한을 갱신합니다. 네이티브 명령, 출력, 작업 기록은 그대로 유지합니다. 나중에 다시 연결하려면 분리 전에 디스크립터를 저장합니다. 명시적으로 닫으면 해당 리소스가 삭제됩니다. 데몬이 다시 시작되거나 세션이 만료되면 이전 리소스를 다시 사용할 수 없습니다.

`process.start` 응답을 받았는지 확실하지 않다면 생성된 `process_resolve_start` 메서드에 `ProcessResolveStartParams(context=..., target_operation_id=...)`를 전달합니다. 명령을 다시 실행하지 않고 원래 시작 작업을 조회합니다. 조회에 성공하면 원래 핸들과 접수 기록, 현재 프로세스 상태를 받습니다. 증거가 없으면 결과는 여전히 불명입니다.

디스크립터를 새로 조회하면 메서드나 한도가 줄어들 수 있습니다. 준비되지 않았다는 응답이나 세션 내부의 프로토콜 오류는 해당 세션을 차단합니다. 전송이 손상되거나 끊기면 그 연결의 모든 로컬 세션 범위가 종료됩니다.

## 바이너리 파일 읽기와 쓰기

절대 경로는 **디바이스 파일 시스템 네임스페이스**를 기준으로 전달합니다. POSIX에서는 `/work/report.txt`, Windows에서는 `/C:/work/report.txt`와 `/UNC/server/share/report.txt`가 그 예입니다. 마운트 별칭과 가상 통합 경로는 상위 Harness 실행 환경 계층에서 다룹니다. 작업 디렉터리는 기본 경로를 제공하고 접근 권한은 실행 계정과 구성된 경계가 결정합니다.

필요한 메서드와 파일 시스템 접근 권한을 가진 세션이 준비되면 다음과 같이 파일을 쓰고 읽습니다.

```python
from a13n_envd_client.eip.v1 import EIPPath

path = EIPPath(path="/work/report.txt")

async with session.open_writer(path, mode="upsert") as writer:
    await writer.write(b"Hello from EIP\n")
    committed = await writer.commit()

async with session.open_reader(path) as reader:
    async for chunk in reader:
        print(chunk.decode("utf-8"), end="")
    completion = reader.completion
```

이 예제는 ASCII 바이트를 씁니다. 임의의 UTF-8 스트림은 청크가 문자 중간에서 끝날 수 있으므로 증분 디코더로 처리합니다. 큰 전송은 용량이 제한된 수신처로 스트리밍하여 메모리 사용량을 일정한 범위로 유지합니다.

### 읽기 핸들

`open_reader(path, byte_range=None, transfer_timeout_ms=None)`는 한 번만 진입할 수 있는 `EIPFileReader` 컨텍스트를 반환합니다. 이 컨텍스트는 전송을 연결하고 오프셋과 다이제스트를 검증한 뒤 타입이 지정된 완료 기록과 함께 읽기 핸들을 닫습니다. 열기 결과는 `opened`, 작업 컨텍스트는 `open_context`에서 확인합니다. 최종 상태가 확정되면 `completion`을 사용할 수 있습니다.

### 쓰기 핸들

`open_writer(path, mode=..., executable=None, transfer_timeout_ms=None)`는 한 번만 진입할 수 있는 임시 쓰기용 `EIPFileWriter` 컨텍스트를 반환합니다. 생성된 `FileWriteMode` 또는 해당 문자열 값을 전달합니다. `write()`는 bytes, bytearray, memoryview를 받아 전송 한도를 적용하고 합의된 프레임 크기에 맞춰 청크를 나눕니다.

> [!IMPORTANT]
> 파일을 공개하려면 `await writer.commit()`을 호출합니다. 커밋에 성공하지 않고 컨텍스트를 벗어나면 임시 데이터가 폐기됩니다. 커밋은 스트림을 닫고 SHA-256과 바이트 수를 검증한 뒤 데몬의 커밋 작업을 호출합니다.

`opened`, `transferred_bytes`, `open_context`, `commit_context`와 커밋 후의 `result`에서 작업 기록을 확인합니다. 복구가 필요할 수 있다면 커밋 작업 ID를 보존합니다. 전달된 커밋은 로컬 제한 시간이 지난 후에도 완료될 수 있으며, 취소 요청은 커밋이 진행 중이거나 이미 완료됐다고 보고할 수 있습니다.

## 보존된 프로세스 출력 읽기

`open_output(reference, start_offset=0, observed=None)`으로 실행 중인 프로세스 핸들과 독립적으로 보존 출력을 읽습니다. 참조는 생성된 타입이나 문자열로 전달할 수 있습니다. `observed`에는 같은 출력에서 앞서 확인한 `OutputInfo`를 전달할 수 있습니다.

```python
reader = session.open_output(output_reference)
while not reader.eof:
    page = await reader.read_page(wait_ms=1000)
    consume_bytes(page.data)
    # Persist offsets only under the Host's own output-retention policy.
```

이 코드에 애플리케이션의 `output_reference`와 `consume_bytes`를 전달합니다. 각 `EIPOutputPage`는 `start_offset`, `next_offset`, `data`, `output`, `eof`를 포함합니다. 읽기 객체는 참조, 오프셋, 최신 출력 정보, EOF 상태를 제공합니다. 비동기 반복은 비어 있지 않은 청크를 반환하며 한 페이지에서 1초 단위로 대기합니다.

읽기 객체는 참조 ID, 오프셋의 연속성, 누적값과 완료 상태가 이전 상태로 돌아가지 않는지, 미리보기 접두부가 바뀌지 않는지, 최종 바이트 수가 맞는지를 확인합니다. 기록이 유효하지 않으면 프로토콜 오류로 해당 세션을 차단합니다. EOF는 출력 생성이 끝났고 보존된 출력의 끝까지 읽었음을 뜻합니다. 생성된 바이트를 모두 보존했는지는 `OutputInfo.content_complete`와 생성·보존 바이트 수로 확인합니다.

## 화면 스트리밍

두 화면 스트림 메서드를 모두 제공하는 세션에서 `session.open_screen_stream()`을 사용합니다. 기본값은 주 디스플레이이며, 다른 디스플레이는 `target_id`로 지정합니다. `ScreenFrame`을 반복하며 각 프레임의 `jpeg` 바이트, `width`, `height`, `sequence`, `captured_at_ms`를 읽습니다. 컨텍스트를 벗어나면 캡처를 중지하고 읽기 리소스를 해제합니다.

```python
async with session.open_screen_stream(max_dimension=1280, min_interval_ms=1000) as stream:
    async for frame in stream:
        print(frame.sequence, frame.width, frame.height)
```

기본적으로 스트림은 주기적 새로 고침 사이에 화면 변화가 없는 캡처를 건너뜁니다. 모든 캡처를 내보내려면 `diff_skip=False`를 전달합니다.

## 제한 시간, 취소와 작업 접수 기록

논리적 작업마다 `EIPCallContext`를 지정합니다. 작업 ID는 1–128자이며 JSON-RPC 요청 ID와 별개입니다. 선택 필드인 `timeout_ms`는 양의 uint64입니다. 메서드의 작업 접수 기록 및 재생 규칙에 따라 결과를 대조할 때는 동일한 작업 ID를 유지합니다.

`timeout_ms`를 명시하면 작업에 허용되는 시간이 정해집니다. 로컬에서 요청을 수용할 때는 자체 기한을 적용하고, 응답 대기에는 작업 제한 시간에 코디네이터의 여유 시간을 더합니다. 요청 제한 시간을 설정하지 않았다면 여유 시간은 30초입니다. 이때 60초 작업의 응답은 최대 90초 기다릴 수 있습니다. 작업 제한 시간이 없으면 설정된 요청 제한 시간을 적용합니다. 초기화와 준비 확인에는 각각을 감싸는 기한이 계속 적용됩니다.

취소하거나 연결을 잃거나 로컬 제한 시간이 지나면 다음 행동을 정하기 전에 이미 보낸 변경 작업을 조회합니다. `receipt.get`, 메서드와 기록 보존 기간이 허용하는 재생, 또는 네이티브 상태 조회를 사용합니다. 클라이언트는 결과가 불명인 작업을 자동으로 재시도하지 않습니다. `operation.cancel`은 종료를 요청하므로 최종 상태는 대상 리소스를 조회해 확인합니다.

커스텀 전송 연동은 `RequestCoordinator`를 사용해 디바이스의 단일 읽기 루프, 요청과 응답의 매칭, 수용 한도를 관리합니다. 세션 범위의 작업과 전송에는 `SessionRequester`를 사용합니다. 호출자가 대기를 포기한 요청도 이미 전달됐다면 응답이나 전송 종료 이벤트를 받을 때까지 매칭 정보와 용량을 유지합니다. 호출자 취소 시에도 공유 stdio의 쓰기 작업은 계속됩니다. 일반 연동에서는 이 기본 구성 요소 위의 `EIPSession`과 생성된 클라이언트를 사용합니다.

## 오류 참조

예외와 관련 기록을 확인해 로컬 상태 오류, 전송 실패, 요청과 매칭된 데몬 오류를 구분합니다.

| 예외                      | 의미 및 확인할 기록                                                        |
| ------------------------- | -------------------------------------------------------------------------- |
| `EIPClientError`          | 클라이언트 오류의 기본 타입                                                |
| `EIPProtocolError`        | 잘못된 프레이밍, 요청·응답 매칭, 또는 프로토콜 기록                        |
| `EIPTransportError`       | 유효한 대응 응답을 받기 전에 전송 실패                                     |
| `EIPTransportClosedError` | 전송 연결이 닫힘. 처리 중인 요청이 남아 있을 수 있습니다.                  |
| `EIPConnectionError`      | 연결 또는 메시지 교환 실패. 재시도 전에 작업 접수 기록을 확인합니다.       |
| `EIPRequestTimeoutError`  | 로컬 대기 기한 만료. `dispatched`를 확인합니다.                            |
| `EIPMethodError`          | 요청과 매칭된 유효한 EIP 오류. 타입이 지정된 `error`를 확인합니다.         |
| `EIPSessionStateError`    | 세션 또는 헬퍼의 로컬 상태가 잘못됐거나 메서드를 사용할 수 없음            |
| `EIPTransferError`        | 전송이 초기화되거나 실패함. `status`와 `offset` 정보가 제공될 수 있습니다. |

커스텀 전송 방식은 `EIPTransport`를 구현하고 `EIPTransportFrame`을 통해 `ControlFrame` 또는 생성된 바이너리 `DataFrame`을 교환합니다. 프레이밍, 크기 한도, 직렬화, 수명주기의 의미를 유지해야 합니다. 프로비저닝은 계속 호스트가 담당합니다.

## 생성된 메서드 참조

`a13n_envd_client.eip.v1`에서 매개변수와 결과 모델, 열거형, 코덱, `EIP_PROTOCOL_VERSION`, 저수준 `EIPClient`를 가져옵니다. 아래 표는 해당 모듈의 `METHODS` 메타데이터를 따릅니다. 와이어 정의는 IDL과 생성기가 관리합니다. 스키마가 바뀌면 IDL 소스를 갱신하고 클라이언트 모듈을 다시 생성합니다.

메서드를 호출하기 전에 초기화된 디스크립터를 확인합니다. 생성된 Python 메서드의 존재 여부와 데몬 구성에서 해당 메서드를 제공하는지는 따로 확인해야 합니다.

아래 네이티브 접근성 읽기는 `active_only` 재생을 사용합니다. 네이티브 변경 작업은 타입이 지정된 매개변수와 `AccessibilityMutationResult`를 갖는 정확한 `computer.ax_*`, `computer.uia_*`, `computer.atspi_*` 메서드를 사용하며 모두 `terminal_evidence`를 적용합니다. 생성된 `METHODS` 맵에는 AX 19개, UIA 32개, AT-SPI 30개의 변경 작업을 비롯해 모든 작업이 정확한 이름으로 나열됩니다. 호출 전에 협상을 통해 사용할 수 있는 메서드 목록을 확인합니다.

| EIP 메서드                     | Python 메서드                  | 매개변수                          | 결과                              | 재생 유형           |
| ------------------------------ | ------------------------------ | --------------------------------- | --------------------------------- | ------------------- |
| `browser.describe`             | `browser_describe`             | `BrowserDescribeParams`           | `BrowserState`                    | `ledger_external`   |
| `browser.open_cdp`             | `browser_open_cdp`             | `BrowserOpenCdpParams`            | `BrowserState`                    | `ledger_external`   |
| `browser.prepare`              | `browser_prepare`              | `BrowserPrepareParams`            | `BrowserState`                    | `ledger_external`   |
| `browser.stop`                 | `browser_stop`                 | `BrowserStopParams`               | `BrowserState`                    | `ledger_external`   |
| `computer.a11y_describe`       | `computer_a11y_describe`       | `ComputerA11yDescribeParams`      | `AccessibilityDescription`        | `active_only`       |
| `computer.a11y_find`           | `computer_a11y_find`           | `ComputerA11yFindParams`          | `AccessibilityTree`               | `active_only`       |
| `computer.a11y_inspect`        | `computer_a11y_inspect`        | `ComputerA11yInspectParams`       | `AccessibilityTree`               | `active_only`       |
| `computer.a11y_range`          | `computer_a11y_range`          | `ComputerA11yRangeParams`         | `AccessibilityRangeResult`        | `active_only`       |
| `computer.a11y_range_read`     | `computer_a11y_range_read`     | `ComputerA11yRangeReadParams`     | `AccessibilityRangeResult`        | `active_only`       |
| `computer.a11y_read`           | `computer_a11y_read`           | `ComputerA11yReadParams`          | `AccessibilityContent`            | `active_only`       |
| `computer.a11y_roots`          | `computer_a11y_roots`          | `ComputerA11yRootsParams`         | `AccessibilityTree`               | `active_only`       |
| `computer.read_clipboard`      | `computer_read_clipboard`      | `ComputerReadClipboardParams`     | `ComputerReadClipboardResult`     | `active_only`       |
| `computer.write_clipboard`     | `computer_write_clipboard`     | `ComputerWriteClipboardParams`    | `ComputerWriteClipboardResult`    | `terminal_evidence` |
| `computer.describe`            | `computer_describe`            | `ComputerDescribeParams`          | `ComputerDescribeResult`          | `active_only`       |
| `computer.observe`             | `computer_observe`             | `ComputerObserveParams`           | `ComputerObserveResult`           | `active_only`       |
| `computer.zoom`                | `computer_zoom`                | `ComputerZoomParams`              | `ComputerZoomResult`              | `active_only`       |
| `computer.close_observation`   | `computer_close_observation`   | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`       |
| `computer.open_screen_stream`  | `computer_open_screen_stream`  | `ComputerOpenScreenStreamParams`  | `ComputerOpenScreenStreamResult`  | `active_only`       |
| `computer.close_screen_stream` | `computer_close_screen_stream` | `ComputerCloseScreenStreamParams` | `ComputerCloseScreenStreamResult` | `active_only`       |
| `computer.click`               | `computer_click`               | `ComputerClickParams`             | `ComputerActionResult`            | `terminal_evidence` |
| `computer.move`                | `computer_move`                | `ComputerMoveParams`              | `ComputerActionResult`            | `terminal_evidence` |
| `computer.drag`                | `computer_drag`                | `ComputerDragParams`              | `ComputerActionResult`            | `terminal_evidence` |
| `computer.scroll`              | `computer_scroll`              | `ComputerScrollParams`            | `ComputerActionResult`            | `terminal_evidence` |
| `computer.type_text`           | `computer_type_text`           | `ComputerTypeTextParams`          | `ComputerActionResult`            | `terminal_evidence` |
| `computer.press_keys`          | `computer_press_keys`          | `ComputerPressKeysParams`         | `ComputerActionResult`            | `terminal_evidence` |
| `device.describe`              | `device_describe`              | `DeviceDescribeParams`            | `DeviceDescribeResult`            | `ledger_external`   |
| `device.metrics`               | `device_metrics`               | `DeviceMetricsParams`             | `DeviceMetricsResult`             | `ledger_external`   |
| `directory.list`               | `directory_list`               | `DirectoryListParams`             | `DirectoryListResult`             | `ledger_external`   |
| `egress.update`                | `egress_update`                | `EgressUpdateParams`              | `EgressUpdateResult`              | `ledger_external`   |
| `environment.describe`         | `environment_describe`         | `EnvironmentDescribeParams`       | `EnvironmentDescribeResult`       | `active_only`       |
| `environment.readiness`        | `environment_readiness`        | `EnvironmentReadinessParams`      | `EnvironmentReadinessResult`      | `active_only`       |
| `file.abort_writer`            | `file_abort_writer`            | `FileWriterAbortParams`           | `FileWriterAbortResult`           | `active_only`       |
| `file.close_reader`            | `file_close_reader`            | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`       |
| `file.commit_writer`           | `file_commit_writer`           | `FileWriterCommitParams`          | `FileWriterCommitResult`          | `terminal_evidence` |
| `file.copy`                    | `file_copy`                    | `FileCopyParams`                  | `FileCopyResult`                  | `terminal_evidence` |
| `file.discover_documents`      | `file_discover_documents`      | `FileDiscoverDocumentsParams`     | `FileDiscoverDocumentsResult`     | `active_only`       |
| `file.find`                    | `file_find`                    | `FileFindParams`                  | `FileFindResult`                  | `active_only`       |
| `file.list`                    | `file_list`                    | `FileListParams`                  | `FileListResult`                  | `active_only`       |
| `file.mkdir`                   | `file_mkdir`                   | `FileMkdirParams`                 | `FileMkdirResult`                 | `terminal_evidence` |
| `file.move`                    | `file_move`                    | `FileMoveParams`                  | `FileMoveResult`                  | `terminal_evidence` |
| `file.open_reader`             | `file_open_reader`             | `FileReaderOpenParams`            | `FileReaderOpenResult`            | `active_only`       |
| `file.open_writer`             | `file_open_writer`             | `FileWriterOpenParams`            | `FileWriterOpenResult`            | `active_only`       |
| `file.patch_text`              | `file_patch_text`              | `FilePatchTextParams`             | `FilePatchTextResult`             | `terminal_evidence` |
| `file.read_text`               | `file_read_text`               | `FileReadTextParams`              | `FileReadTextResult`              | `active_only`       |
| `file.remove`                  | `file_remove`                  | `FileRemoveParams`                | `FileRemoveResult`                | `terminal_evidence` |
| `file.search`                  | `file_search`                  | `FileSearchParams`                | `FileSearchResult`                | `active_only`       |
| `file.stat`                    | `file_stat`                    | `FileStatParams`                  | `FileStatResult`                  | `active_only`       |
| `file.tree`                    | `file_tree`                    | `FileTreeParams`                  | `FileTreeResult`                  | `active_only`       |
| `file.write_text`              | `file_write_text`              | `FileWriteTextParams`             | `FileWriteTextResult`             | `terminal_evidence` |
| `initialize`                   | `initialize`                   | `InitializeParams`                | `InitializeResult`                | `ledger_external`   |
| `operation.cancel`             | `operation_cancel`             | `OperationCancelParams`           | `OperationCancelResult`           | `active_only`       |
| `output.read`                  | `output_read`                  | `OutputReadParams`                | `OutputReadResult`                | `active_only`       |
| `output.release`               | `output_release`               | `OutputReleaseParams`             | `OutputReleaseResult`             | `terminal_evidence` |
| `port.inspect`                 | `port_inspect`                 | `PortInspectParams`               | `PortInspectResult`               | `active_only`       |
| `port.wait`                    | `port_wait`                    | `PortWaitParams`                  | `PortWaitResult`                  | `active_only`       |
| `process.close_stdin`          | `process_close_stdin`          | `ProcessCloseStdinParams`         | `ProcessCloseStdinResult`         | `terminal_evidence` |
| `process.inspect`              | `process_inspect`              | `ProcessInspectParams`            | `ProcessInspectResult`            | `active_only`       |
| `process.kill`                 | `process_kill`                 | `ProcessKillParams`               | `ProcessKillResult`               | `terminal_evidence` |
| `process.release`              | `process_release`              | `ProcessReleaseParams`            | `ProcessReleaseResult`            | `terminal_evidence` |
| `process.resolve_start`        | `process_resolve_start`        | `ProcessResolveStartParams`       | `ProcessStartResult`              | `active_only`       |
| `process.signal`               | `process_signal`               | `ProcessSignalParams`             | `ProcessSignalResult`             | `terminal_evidence` |
| `process.start`                | `process_start`                | `ProcessStartParams`              | `ProcessStartResult`              | `terminal_evidence` |
| `process.wait`                 | `process_wait`                 | `ProcessWaitParams`               | `ProcessWaitResult`               | `active_only`       |
| `process.write_stdin`          | `process_write_stdin`          | `ProcessWriteStdinParams`         | `ProcessWriteStdinResult`         | `terminal_evidence` |
| `receipt.get`                  | `receipt_get`                  | `ReceiptGetParams`                | `ReceiptGetResult`                | `active_only`       |
| `session.attach`               | `session_attach`               | `SessionAttachParams`             | `SessionOpenResult`               | `ledger_external`   |
| `session.close`                | `session_close`                | `SessionCloseParams`              | `SessionCloseResult`              | `ledger_external`   |
| `session.detach`               | `session_detach`               | `SessionDetachParams`             | `SessionDetachResult`             | `ledger_external`   |
| `session.keepalive`            | `session_keepalive`            | `SessionKeepaliveParams`          | `SessionKeepaliveResult`          | `ledger_external`   |
| `session.open`                 | `session_open`                 | `SessionOpenParams`               | `SessionOpenResult`               | `ledger_external`   |
| `shell.exec`                   | `shell_exec`                   | `ShellExecParams`                 | `ShellExecResult`                 | `terminal_evidence` |

정확한 필드와 검증 제약 조건은 요청 모델의 스키마를 조회해 확인합니다.

```python
from a13n_envd_client.eip.v1 import FileReadTextParams, METHODS

schema = FileReadTextParams.model_json_schema()
assert "context" in schema["properties"]
assert "file.read_text" in METHODS
```

[EIP 계약](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-envd)은 작업 결과, 접수 기록의 보존 기간, 전송 무결성, 호환성을 설명합니다. 변경 작업의 결과가 불명일 때는 이 계약의 재생 규칙을 따릅니다. 새 작업 ID는 새 작업을 뜻합니다.

## 검증과 상위 API 선택

저장소 체크아웃에서 프로토콜 픽스처 기반 클라이언트 테스트를 실행합니다.

```console
uv run --locked pytest packages/a13n-envd-client/tests
```

이 테스트는 프레이밍, 세션, 오류, 전송, 출력을 검증합니다. 네이티브 정리와 데몬 가용성은 Envd 통합 테스트로 확인합니다. 상위 샌드박스는 호스트가 구성합니다. 호스트가 프로세스 시작과 런타임 준비를 맡는다면 [Local Envd](index.md#try-local-envd)를, 애플리케이션 도구에는 [실행 환경 작업](../environments/operations.md)을 사용합니다.
