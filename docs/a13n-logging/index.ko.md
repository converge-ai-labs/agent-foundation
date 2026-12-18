---
title: 로깅
description: 애플리케이션이 시작될 때 a13n-logging으로 구조화된 JSON 로그 또는 콘솔 로그를 설정하고, 관련 로그를 연결할 컨텍스트 필드를 바인딩합니다.
---

`a13n-logging`으로 Python 로그를 터미널, JSON 수집기, 또는 로테이션하는 JSON 파일에 보낼 수 있습니다. 실행 프로그램에서 출력을 설정하고, 애플리케이션 전반에서 네임스페이스별 로거를 사용하세요.

## 로컬 예제 실행

1. Python 3.13 이상을 사용하는 애플리케이션에서 `uv add a13n-logging`으로 패키지를 설치합니다.
2. 다음 코드를 `logging_example.py`로 저장합니다.
3. `uv run python logging_example.py`를 실행합니다.

```python
from a13n_logging import LogFormat, configure_logging, get_logger, log_context

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")

with log_context(job_id="job-example"):
    logger.info("job_started", extra={"attempt": 1})
```

표준 출력에 JSON 레코드 하나가 표시됩니다. `message`는 `job_started`, `job_id`는 `job-example`, `attempt`는 `1`입니다. 레코드에는 UTC `timestamp`, `level`, `logger`도 포함됩니다. 터미널에서 읽기 쉽게 표시하려면 `LogFormat.pretty`로 바꾸세요. 이 형식은 Rich를 사용합니다.

## 실행 프로그램에서 로깅 설정

실행 프로그램에서 `configure_logging()`을 한 번 호출하세요. `my_application`이나 `a13n_harness`처럼 설정할 Python 로거의 네임스페이스를 모두 지정합니다. 라이브러리 모듈에서는 `get_logger(__name__)`을 사용하고 핸들러는 실행 프로그램에서 설정합니다.

| 키워드 인수                   | 기본값             | 용도                                                                                              |
| ----------------------------- | ------------------ | ------------------------------------------------------------------------------------------------- |
| `level: str`                  | `"INFO"`           | 표준 로그 레벨을 대소문자 구분 없이 지정합니다. 유효하지 않은 레벨을 지정하면 설정에 실패합니다.  |
| `log_format: LogFormat`       | `LogFormat.pretty` | 표준 출력 형식으로 `pretty` 또는 `json` 열거형 값을 선택합니다.                                   |
| `logger_names: Sequence[str]` | `()`               | 적용할 네임스페이스를 선택합니다. 기본값인 빈 시퀀스를 사용하면 설정하는 네임스페이스가 없습니다. |
| `stdout: bool`                | `True`             | 레코드를 표준 출력으로 보냅니다.                                                                  |
| `file: LogFile \| None`       | `None`             | 표준 출력 형식과 독립적으로 로테이션하는 JSON 파일을 추가합니다.                                  |

설정은 `logging.config.dictConfig()`를 통해 즉시 반영됩니다. 지정한 네임스페이스에는 핸들러와 `propagate=False`가 적용되며, 나머지 로거는 활성 상태를 유지합니다.

stdio MCP처럼 표준 출력을 프로토콜 전송에 사용하려면 로그를 파일에만 쓰세요. 로깅을 설정하기 전에 상위 디렉터리를 만듭니다.

`LogFile`에서 로테이션할 파일 경로, 최대 바이트 수, 보관할 백업 수를 선택합니다. 파일 레코드는 항상 JSON으로 기록되며, 표준 출력 형식은 `LogFormat`으로 별도 설정합니다.

```python
from pathlib import Path
from a13n_logging import LogFile, LogFormat, configure_logging

Path("logs").mkdir(exist_ok=True)
configure_logging(
    stdout=False,
    logger_names=("my_application",),
    file=LogFile(path=Path("logs/app.jsonl"), max_bytes=10_000_000, backups=5),
)
```

새 레코드를 추가하면 `max_bytes`를 넘는 경우, 현재 파일을 `.1`로 옮기고 이전 백업의 번호를 하나씩 올립니다. `backups`는 현재 파일을 제외한 보관 파일의 수입니다. `max_bytes`와 `backups`는 모두 양수여야 합니다. 프로세스마다 별도의 로그 경로를 쓰세요. 표준 출력과 파일은 각각 또는 함께 활성화할 수 있습니다. 다른 대상으로 로그를 보내려면 표준 라이브러리 핸들러를 직접 설정하세요.

## 컨텍스트 필드와 예외

작업이나 요청을 `log_context(**fields)`로 감싸면 설정된 핸들러가 처리하는 모든 레코드에 관련 식별자가 붙습니다. 첫 번째 예제에서는 블록이 `job_id`를 추가하고 개별 로그 호출이 `attempt`를 추가합니다.

컨텍스트가 중첩되면 안쪽 블록의 필드가 같은 이름의 상위 필드를 덮어씁니다. 명시한 `extra`와 표준 레코드 속성이 컨텍스트 필드보다 우선합니다. 동시 실행 태스크는 각자의 컨텍스트를 쓰며, 블록 안에서 시작한 태스크는 그 블록의 값을 상속합니다. 사용자 정의 핸들러에도 컨텍스트 필드를 포함하려면 `a13n_logging.context.ContextFilter`를 추가하세요.

`JsonFormatter`는 앞서 설명한 표준 필드와 예약되지 않은 추가 필드를 간결한 JSON으로 출력합니다. JSON으로 인코딩할 수 없는 값은 `str(value)`로 변환합니다. `PrettyFormatter`는 Rich를 사용해 로거, 메시지, 정렬한 `key=value` 필드를 표시합니다.

### 예외 상세 수준 선택

예외 메시지와 트레이스백을 보려면 `logger.exception(...)`을 사용하세요. 실행 페이로드를 제외하고 예외 타입과 스택 위치를 바탕으로 장애를 진단하려면 `exception_details(error)`를 사용합니다.

```python
from a13n_logging import LogFormat, configure_logging, exception_details, get_logger

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")
try:
    raise ValueError("private execution payload")
except ValueError as error:
    logger.warning("job_failed", extra={"exceptions": exception_details(error)})
```

이 레코드에는 `ValueError` 타입과 스택 위치가 포함되며 `private execution payload` 문자열은 제외됩니다. 이 헬퍼는 예외의 원인, 컨텍스트, 예외 그룹을 따라갑니다. 최대 32개 예외에 대해 부모 인덱스와 확인할 수 있는 정수 상태 코드 또는 errno를 보관하며, 예외마다 최대 64개 프레임을 기록합니다. 메시지, 지역 변수, 소스 코드 줄, 응답 본문은 제외합니다. 파일 경로와 함수 이름은 남습니다. 헬퍼가 애플리케이션의 다른 필드까지 가리지 않으므로 기록할 필드는 직접 선택하세요.

사용자 정의 핸들러를 위해 패키지는 위에서 사용한 설정·컨텍스트 헬퍼와 함께 `JsonFormatter`와 `PrettyFormatter`를 내보냅니다. Harness 트레이스와 의미 단위 이벤트는 [관찰](../a13n-harness/observation.md)을 참고하세요.

## 검증

저장소 체크아웃에서 작업할 때는 루트 디렉터리에서 로깅 테스트를 실행하세요.

```console
uv run --locked pytest packages/a13n-logging/tests
```

로깅 패키지는 Harness, Service와 별도로 릴리스합니다. [패키지 README](https://github.com/converge-ai-labs/agent-foundation/blob/main/packages/a13n-logging/README.md)와 [릴리스 모델](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md)을 참고하세요.
