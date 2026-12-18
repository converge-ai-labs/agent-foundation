---
title: Conexão com Envd remoto
sidebarTitle: Envd remoto
description: Conecte ao Host máquinas físicas, VMs ou contêineres que já executam Envd, por HTTP(S) direto ou túneis WebSocket reversos.
---

Conecte-se a uma máquina que executa `a13n-envd` sob controle de um operador, em uma das duas direções:

- **`http_envd`:** o Host inicia uma conexão HTTP(S) com o daemon Envd existente.
- **`websocket_envd`:** o Envd abre uma conexão de saída até o listener WebSocket do Host, inclusive atrás de NAT ou firewall.

Os dois provedores só oferecem conexão. Fechar uma execução desconecta a sessão e mantém a máquina remota e os arquivos do workspace.

## Conecte-se a um daemon HTTP existente

Forneça ao provedor integrado `http_envd` a origem HTTPS base do daemon (ou HTTP em loopback), o `device_id` esperado e o token bearer. Depois, use o conector em [`PreparedSource`](../a13n-harness/environments.md#supply-a-source):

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

Mantenha a verificação TLS habilitada para endpoints remotos. Configure CAs personalizadas em `HttpEnvdProviderRuntime.verify`.

## Integre um Host WebSocket reverso

Mantenha um registro `WebSocketEnvdConnections` no processo do servidor, autentique os upgrades de conexão `eip.v1` recebidos e construa um conector `websocket_envd`:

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

## Saída de rede da sessão e referências de credenciais

Passe a política `session` na receita do conector para controlar a saída de rede e injetar segredos do Host como marcadores em um Envd Linux compatível. Para isolamento em VM convidada, selecione `session.isolation`:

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

Consulte [Controle de saída de rede da sessão](../a13n-envd/egress.md) e [Isolamento da execução](../a13n-envd/isolation.md) para os pré-requisitos do daemon.

## Estado, concorrência e recuperação

- **`EnvironmentState`:** armazena o `device_id` portável, sem URLs ou segredos.
- **`EnvdSessionRecovery`** (`a13n_harness.environment.session_recovery`): guarda um checkpoint privado do Host em `EnvdSessionState`. Assim, execuções consecutivas podem se reconectar à mesma sessão retida na mesma geração do daemon, sem repetir comandos cujo desfecho seja desconhecido.

## Conecte-se ao Service

- **Harness UI:** pareie usando `a13n-envd connect` ([Conecte e aprove o Envd](../a13n-harness-ui/environments-and-projects.md#connect-and-approve-envd)), associe o dispositivo em [Adicione vínculos de dispositivo](../a13n-harness-ui/environments-and-projects.md#add-device-bindings), [habilite comandos](../a13n-envd/configuration.md#enable-commands), mantenha [instâncias e Hosts salvos](../a13n-envd/configuration.md#saved-instances-and-hosts) ou [revogue um dispositivo](../a13n-harness-ui/environments-and-projects.md#revoke-a-device).
- **Service:** faça o pareamento de saída em [Conecte um computador cliente](../a13n-service/environments.md#connect-a-client-computer) ou registre um daemon HTTP em [Registre um destino externo](../a13n-service/environments.md#register-an-external-target).
