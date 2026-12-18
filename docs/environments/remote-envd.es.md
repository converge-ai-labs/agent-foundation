---
title: Conectar con Envd remoto
sidebarTitle: Envd remoto
description: Conecta equipos físicos, máquinas virtuales o contenedores con Envd a tu host por HTTP(S) directo o un túnel WebSocket inverso.
---

Conéctate en cualquiera de estas direcciones con un equipo que ejecute `a13n-envd` y que administre un operador:

- **`http_envd`:** El host se conecta a un daemon Envd existente por HTTP(S).
- **`websocket_envd`:** Envd abre una conexión saliente al punto de escucha WebSocket del host. Funciona detrás de NAT o de un firewall.

Ambos proveedores se limitan a conectar. Al cerrar una ejecución, se desvincula la sesión y se conservan el equipo remoto y los archivos del espacio de trabajo.

## Conectar con un daemon HTTP existente

Pasa el origen base HTTPS del daemon (o HTTP por bucle local), el `device_id` esperado y el token Bearer al proveedor integrado `http_envd`. Después, envuélvelo en [`PreparedSource`](../a13n-harness/environments.md#supply-a-source):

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

Mantén activa la verificación TLS en endpoints remotos. Configura CA personalizadas mediante `HttpEnvdProviderRuntime.verify`.

## Integrar un host de WebSocket inverso

Administra un registro `WebSocketEnvdConnections` en el proceso servidor, autentica las solicitudes entrantes de cambio de protocolo `eip.v1` y construye un conector `websocket_envd`:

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

## Tráfico saliente de sesión y referencias a credenciales

Pasa una política `session` en la receta del conector para aplicar tráfico saliente controlado e inyectar secretos del host mediante marcadores en un Envd Linux compatible. También puedes elegir aislamiento con una VM invitada mediante `session.isolation`:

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

Consulta los requisitos del daemon en [Tráfico saliente controlado de sesión](../a13n-envd/egress.md) y [Aislamiento de ejecución](../a13n-envd/isolation.md).

## Estado, concurrencia y recuperación

- **`EnvironmentState`** conserva el `device_id` portable, sin URL ni secretos.
- **`EnvdSessionRecovery`** (`a13n_harness.environment.session_recovery`) guarda un punto de control `EnvdSessionState` privado del host. Así, ejecuciones consecutivas pueden volver a vincularse a la misma sesión retenida dentro de la misma generación del daemon sin reproducir comandos inciertos.

## Conectar con Service

- **Harness UI:** Vincula el equipo con `a13n-envd connect` ([Conectar y aprobar Envd](../a13n-harness-ui/environments-and-projects.md#connect-and-approve-envd)), adjúntalo mediante [Añadir vinculaciones de dispositivos](../a13n-harness-ui/environments-and-projects.md#add-device-bindings), [habilita comandos](../a13n-envd/configuration.md#enable-commands), conserva [instancias y hosts guardados](../a13n-envd/configuration.md#saved-instances-and-hosts) o [revoca un dispositivo](../a13n-harness-ui/environments-and-projects.md#revoke-a-device).
- **Service:** Vincula una conexión saliente siguiendo [Conectar un equipo cliente](../a13n-service/environments.md#connect-a-client-computer), o registra un daemon HTTP en [Registrar un destino externo](../a13n-service/environments.md#register-an-external-target).
