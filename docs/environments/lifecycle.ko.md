---
title: 생명주기와 상태
description: 대상 프로비저닝(EnvironmentProvider), 연결을 미리 열지 않는 커넥터(EnvironmentConnector), 실행별 작업 범위(EnvironmentExecution)를 구분합니다.
---

여러 실행에서 워크스페이스를 재사용하려면 대상과 개별 실행을 별도로 관리하세요. 호스트는 대상을 생성하거나 시작한 뒤 참조를 저장합니다. Harness는 그 대상에서 실행을 열고 실행이 끝나면 닫습니다.

## 세 가지 객체

| 객체                   | 용도                                                                                                       |
| ---------------------- | ---------------------------------------------------------------------------------------------------------- |
| `EnvironmentProvider`  | 계정 범위의 Service 클라이언트로 대상을 생성, 시작, 검사, 중지, 갱신, 제거합니다.                          |
| `EnvironmentConnector` | 생성 시 활성 클라이언트를 획득하지 않고, 반복해서 사용할 고정 대상 하나를 설명합니다.                      |
| `EnvironmentExecution` | `await connector.open()` 후 지원되는 작업에 접근합니다. 자체 클라이언트와 핸들, `execution_id`를 갖습니다. |

커넥터는 실행 간에 재사용하고 소유 주체마다 별도의 실행을 여세요. 실행을 열면 이미 준비된 대상에 바로 연결됩니다. 저장했던 대상이 사라지면 호스트의 생명주기 처리로 돌아가 기존 작업을 조정하거나 대체 대상을 프로비저닝합니다.

실행을 닫으면 백엔드에 따라 리소스를 해제합니다. 네이티브 Docker와 E2B는 관찰 연결을 끊고, Direct Local은 소유한 프로세스를 정리하며, Envd는 세션 리소스를 정리합니다. 관리 클라이언트를 닫으면 해당 클라이언트를 해제합니다. 실행이나 런타임을 닫으면 로컬 연결 핸들은 해제하지만 기반 대상은 후속 실행을 위해 보존합니다.

## 실행 전에 대상 관리 및 상태 발행

관리형 대상은 다음 순서로 처리합니다.

1. 호스트 동시성 정책에 따라 생명주기 작업의 권한을 획득하고 현재 상태를 불러옵니다.
2. 대상이 선택되지 않았으면 생성하고, 보존된 대상이 있으면 시작합니다.
3. 결과 상태를 발행합니다. 작업이 실패하기 전에 관찰한 상태도 포함합니다.
4. 발행한 상태를 바탕으로 대상을 고정한 커넥터를 구성해 실행에 전달합니다.

아래 비동기 연동 예제에는 `a13n-service`, Docker 계정 설정, 자체 `state_store`, `executable`이 필요합니다. `PreparedSource`는 [Harness 실행 환경 가이드](../a13n-harness/environments.md#supply-a-source)의 호스트 클래스입니다. 불러오기·관리·발행 순서 전체의 동시성 제어와 취소 상황에서도 안전한 발행을 호스트에 구현하세요. 제공자 I/O는 데이터베이스 트랜잭션 밖에서 수행합니다. 표시한 작업 ID는 예시입니다. 실제로는 상태를 조정하는 동안에도 원래 생명주기 작업의 ID를 유지하세요.

```python
from a13n_service.providers.environments.docker.definition import DOCKER
from a13n_service.providers.environment.errors import observed_environment_state

recipe = {"image": "ghcr.io/converge-ai-labs/a13n-sandbox:dev"}
state = await state_store.load(environment_key)
async with await DOCKER.open_provider(configuration=account_configuration) as provider:
    try:
        if state is None:
            state = await provider.create(recipe, environment_id="env-workspace", operation_id="op-create")
        else:
            state = await provider.start(recipe, environment_id="env-workspace", state=state, operation_id="op-start")
    except BaseException as error:
        observed = observed_environment_state(error, state)
        await state_store.publish(environment_key, observed)
        raise
    await state_store.publish(environment_key, state)
    connector = DOCKER.execution.execution_connector(
        DOCKER.execution_environment(recipe), configuration=account_configuration,
        environment_id="env-workspace", state=state
    )

result = await executable.run("Continue the task", environment=PreparedSource(connector))
```

발행 후 호스트 레코드가 재사용 대상을 식별합니다. `EnvironmentState`에는 자격 증명 없는 참조만 담습니다. 활성 클라이언트나 마운트 권한, 제거 권한은 포함하지 않습니다. 커넥터는 분리된 복사본을 유지하며 실행을 마친 뒤 저장할 관리 상태를 생성하지 않습니다. `HarnessState.environment_states`는 마운트 참조를 요약하고 정본은 호스트 레코드에 남습니다.

대상을 할당한 후에도 준비 상태 검사에서 실패할 수 있습니다. `EnvironmentManagementError`와 `EnvironmentManagementCancelled`는 관찰한 상태를 보존합니다. `observed_environment_state(error, previous)`는 예외 체인을 따라 해당 상태를 찾고 없으면 이전 참조를 반환합니다. 확인된 `None`은 참조가 지워졌다는 뜻입니다. 생명주기 작업 권한을 반납하기 전에 호스트의 조건부 갱신 정책에 따라 관찰 상태를 발행합니다.

## 대상 명시적 제거

호스트에서 대상 사용을 끝내기로 결정하면 관리 제공자를 사용하세요. 아래 예제는 앞과 동일한 호스트 발행 및 동시성 설정을 사용합니다.

```python
async with await definition.open_provider(
    configuration=account_configuration, credential=current_credential
) as provider:
    try:
        await provider.destroy(recipe, environment_id="env-workspace", state=state, operation_id="op-destroy")
    except BaseException as error:
        await state_store.publish(environment_key, observed_environment_state(error, state))
        raise
    await state_store.publish(environment_key, None)
```

대상의 제거 또는 부재를 확인한 뒤 저장된 참조를 지우세요. 결과가 불확실하면 확인에 쓸 수 있도록 알려진 참조를 유지합니다. 제거는 검증한 리소스와 제공자 소유 데이터에 적용됩니다. 호스트 디렉터리, 바인드 소스, 관련 없는 볼륨은 원래 소유자에게 남습니다.

## 관리 및 실행 메서드

현재 단계에 맞는 작업을 표에서 선택하세요.

| 메서드                                                     | 결과 또는 효과                                                               |
| ---------------------------------------------------------- | ---------------------------------------------------------------------------- |
| `definition.open_provider(...)`                            | 계정 관리 클라이언트를 엽니다. 대상을 선택하거나 변경하지 않습니다.          |
| `provider.create(recipe, ..., operation_id=...)`           | 새 대상을 만들거나 같은 할당 작업의 상태를 조정합니다.                       |
| `provider.start(recipe, ..., state=..., operation_id=...)` | 상태가 가리키는 대상을 해당 재개 규약에 따라 시작합니다.                     |
| `provider.inspect(recipe, ..., state=...)`                 | 대상을 변경하지 않고 상태(`running`, `stopped`, `absent`)와 참조를 읽습니다. |
| `provider.stop(...)` / `destroy(...)`                      | 지원하는 경우 명시적으로 생명주기 상태를 변경합니다.                         |
| `provider.keepalive(...)`                                  | 호스트에서 예약한 갱신을 실행합니다.                                         |
| `definition.execution.execution_connector(...)`            | 검증된 고정 대상 커넥터를 만듭니다.                                          |
| `connector.open()`                                         | 준비된 새 실행을 엽니다.                                                     |
| `execution.check_ready(families)`                          | 현재 실행의 준비 상태를 읽기 전용으로 확인합니다.                            |
| `execution.close()`                                        | 해당 실행을 멱등적으로 정리합니다.                                           |

관리 클라이언트를 닫은 후에도 커넥터는 사용할 수 있습니다. 빌린 런타임은 별도의 호스트 소유자가 관리합니다. 필요한 계정 설정을 전달하고 기존 런타임을 빌릴 때는 자격 증명을 생략하며, 사용자가 모두 끝낸 후에 런타임을 닫으세요. Local Envd에는 이 호스트 런타임이 필요합니다. HTTP와 WebSocket Envd는 연결만 제공하는 제공자입니다.

## 실패 처리

다음 작업을 결정하기 전에 오류를 확인하세요. 관리와 제공자 경계에서는 `EnvironmentProviderError`를, 작업에서는 `EnvironmentError`를 사용합니다. 사용자에게는 `safe_projection()` 결과를 보여 주고 로컬 진단에는 전체 예외를 보관합니다.

| 결과 확실성      | 다음 단계                                                       |
| ---------------- | --------------------------------------------------------------- |
| `not_dispatched` | 입력이나 런타임 조건을 수정한 뒤 다시 시도할지 결정합니다.      |
| `known`          | 확인한 결과를 처리합니다. 재시도 지원 여부는 별도로 확인합니다. |
| `unknown`        | 재시도 전에 원래 작업과 대상을 확인하거나 상태를 조정합니다.    |

제어 평면 검사가 실패하면 제공자가 다시 응답할 때까지 대상의 상태를 알 수 없는 것으로 취급합니다. 다시 연결하려면 새 실행을 명시적으로 열거나 Harness 마운트를 교체하세요. 새 실행에서는 새 프로세스, 출력, Computer Use 참조를 사용합니다.

Envd는 [호스트 복구 힌트](remote-envd.md#state-concurrency-and-recovery)로 보존된 세션에 다시 연결할 수 있습니다. 이 힌트는 이식 가능한 대상 상태와 별도로 보존합니다. 재연결은 작업을 다시 실행하지 않으며 이전 실행의 참조도 복원하지 않습니다. 중지, 파일시스템 보존, 만료 동작은 [제공자 비교](cloud-providers.md#reconnection-and-lifecycle)를 참고하세요.
