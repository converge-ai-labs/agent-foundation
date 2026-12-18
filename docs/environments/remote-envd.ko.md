---
title: 원격 Envd 연결
sidebarTitle: 원격 Envd
description: Envd를 실행 중인 기존 물리 머신, VM, 컨테이너를 직접 HTTP(S) 또는 역방향 WebSocket 터널로 호스트에 연결합니다.
---

운영자가 관리하는 `a13n-envd` 머신에 두 방향 중 하나로 연결할 수 있습니다.

- **`http_envd`:** 호스트가 기존 HTTP(S) Envd 데몬에 연결합니다.
- **`websocket_envd`:** Envd가 호스트의 WebSocket 리스너로 아웃바운드 연결을 시작합니다. NAT나 방화벽 뒤에서도 동작합니다.

두 제공자 모두 연결만 담당합니다. 실행을 닫으면 세션 연결이 분리되지만 원격 머신과 워크스페이스 파일은 그대로 남습니다.

## 기존 HTTP 데몬에 연결

내장 `http_envd` 제공자에 데몬의 기본 HTTPS 오리진(또는 루프백 HTTP), 예상 `device_id`, Bearer 토큰을 전달한 뒤 [`PreparedSource`](../a13n-harness/environments.md#supply-a-source)로 감쌉니다.

```python
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers

(http_envd,) = select_builtin_environment_providers(("http_envd",))
connector = http_envd.execution_connector(
    {"working_directory": "/work/project"},
    configuration={"endpoint": "https://envd.example.com"},
    credential={"token": token_from_your_secret_store},
    environment_id="env-my-project",
    state=EnvironmentState(
        provider_key=http_envd.type,
        state_version="1",
        state={"device_id": "env-remote-machine"},
    ),
)
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

원격 엔드포인트에는 TLS 검증을 계속 사용하세요. 사용자 정의 CA는 `HttpEnvdProviderRuntime.verify`로 설정합니다.

## 역방향 WebSocket 호스트 연동

서버 프로세스에서 `WebSocketEnvdConnections` 레지스트리를 관리하며 들어오는 `eip.v1` 업그레이드를 인증하고 `websocket_envd` 커넥터를 구성합니다.

```python
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.providers.environment.remote_envd.configuration import WebSocketEnvdConnectionConfiguration
from a13n_harness.providers.environment.remote_envd.websocket import WebSocketEnvdProviderRuntime

# 1. Inside your authenticated WebSocket route handler:
# await connections.attach(trusted_registration.device_id, connection)

# 2. Build a connector targeting the attached device_id:
(websocket_envd,) = select_builtin_environment_providers(("websocket_envd",))
connector = websocket_envd.execution_connector(
    {"working_directory": "/work/project"},
    environment_id="env-my-project",
    state=EnvironmentState(
        provider_key=websocket_envd.type,
        state_version="1",
        state={"device_id": "env-remote-machine"},
    ),
    runtime=WebSocketEnvdProviderRuntime(
        connections, WebSocketEnvdConnectionConfiguration(connection_timeout=30)
    ),
)
```

## 세션 이그레스와 자격 증명 참조

커넥터 레시피의 `session` 정책으로 제어 이그레스를 적용합니다. 호환되는 Linux Envd에서는 호스트 측 비밀값을 플레이스홀더로 제공할 수 있습니다. `session.isolation`으로 게스트 VM 격리를 선택할 수도 있습니다.

```python
recipe = {
    "working_directory": "/work/project",
    "session": {
        "egress_mode": "controlled",
        "egress": {
            "destinations": {"mode": "allowlist", "hosts": ["api.github.com"]},
            "secrets": [{
                "env": "GH_TOKEN",
                "source": {"kind": "environment", "name": "HOST_GITHUB_TOKEN"},
                "inject_hosts": ["api.github.com"],
            }],
        },
    },
}
```

데몬 전제 조건은 [제어 세션 이그레스](../a13n-envd/egress.md)와 [실행 격리](../a13n-envd/isolation.md)를 참고하세요.

## 상태, 동시성, 복구

- \*\*`EnvironmentState`\*\*에는 이식 가능한 `device_id`를 저장합니다. URL과 비밀값은 포함하지 않습니다.
- **`EnvdSessionRecovery`**(`a13n_harness.environment.session_recovery`)는 호스트 전용 `EnvdSessionState` 체크포인트를 보관합니다. 연속된 실행이 같은 데몬 세대에서 유지된 동일 세션에 다시 연결할 수 있고, 결과가 불확실한 명령은 다시 실행하지 않습니다.

## Harness UI 및 Service에 연결

- **Harness UI:** `a13n-envd connect`로 페어링한 뒤([Envd 연결 및 승인](../a13n-harness-ui/environments-and-projects.md#connect-and-approve-envd)), [디바이스 바인딩 추가](../a13n-harness-ui/environments-and-projects.md#add-device-bindings)로 연결합니다. [명령 활성화](../a13n-envd/configuration.md#enable-commands), [저장된 인스턴스와 호스트](../a13n-envd/configuration.md#saved-instances-and-hosts), [디바이스 연결 해지](../a13n-harness-ui/environments-and-projects.md#revoke-a-device)도 참고하세요.
- **Service:** [클라이언트 컴퓨터 연결](../a13n-service/environments.md#connect-a-client-computer)에 따라 아웃바운드 페어링하거나, [외부 대상 등록](../a13n-service/environments.md#register-an-external-target)에 따라 HTTP 데몬을 등록합니다.
