---
title: Ambientes
sidebarTitle: Visão geral
description: Ambientes de execução e sandboxes com uma interface unificada para agentes de IA. Leia arquivos, execute comandos de shell e automatize o desktop em diretórios locais, contêineres e sandboxes na nuvem.
---

**Ambientes** oferece uma interface de execução portável para operar em sistemas de arquivos, processos do sistema operacional e interfaces gráficas de desktop. Seu aplicativo ou agente usa a mesma API em um diretório local, em um contêiner Docker ou em uma microVM na nuvem.

O recurso faz parte de `a13n-harness` e também pode ser usado diretamente como biblioteca Python independente, sem um LLM.

## Por onde começar

Siga o [início rápido de ambientes](getting-started.md) para abrir um workspace, gravar e ler um arquivo e liberar os recursos ao terminar. Depois, escolha um guia de acordo com sua tarefa:

| Tarefa                                                                 | Guia                                                                               |
| :--------------------------------------------------------------------- | :--------------------------------------------------------------------------------- |
| **Selecionar um destino de execução**                                  | [Escolher um backend](#choose-a-backend) (local, Docker, E2B e sandboxes na nuvem) |
| **Configurar credenciais e opções de execução**                        | [Configuração de provedores](configuration.md)                                     |
| **Executar comandos e inspecionar fluxos de saída**                    | [Comandos e processos](commands.md)                                                |
| **Inspecionar, buscar e ler arquivos com limites**                     | [Operações](operations.md)                                                         |
| **Gerenciar o ciclo de vida dos destinos e reconectar**                | [Ciclo de vida e estado](lifecycle.md)                                             |
| **Conectar um daemon existente via EIP**                               | [Envd remoto](remote-envd.md)                                                      |
| **Disponibilizar operações de execução como ferramentas para agentes** | [Integração com Harness](../a13n-harness/environments.md)                          |

## Escolher um backend

Há dois modos de execução:

- **Execução nativa:** Usa as APIs de arquivos e shell do próprio backend (`direct_local`, `docker`, `e2b`, `vercel`, `sprites`, `boxd`, `kosa8`).
- **Execução via Envd:** Usa o Protocolo de Interação com Ambientes (EIP) para se conectar a `a13n-envd`. Oferece isolamento por sandbox do sistema operacional, controle de rede de saída, Computer Use (controle de desktop) e telemetria em tempo real.

| Provedor         | Tipo de execução | Como funciona                                                          |
| ---------------- | ---------------- | ---------------------------------------------------------------------- |
| `direct_local`   | Nativa           | Acessa um caminho local existente com a identidade do processo do Host |
| `local_envd`     | Envd             | Conecta-se via stdio a um daemon nativo `a13n-envd` iniciado pelo Host |
| `docker`         | Nativa / Envd    | Executa em um contêiner Docker gerenciado                              |
| `e2b`            | Nativa / Envd    | Executa em um sandbox isolado do E2B na nuvem                          |
| `daytona`        | Envd             | Executa em um sandbox do Daytona na nuvem                              |
| `modal`          | Envd             | Executa em um sandbox serverless do Modal                              |
| `vercel`         | Nativa / Envd    | Executa em um Vercel Sandbox                                           |
| `sprites`        | Nativa / Envd    | Executa em um Fly.io Sprite                                            |
| `boxd`           | Nativa           | Executa em uma VM isolada do boxd                                      |
| `kosa8`          | Nativa           | Executa em um sandbox de microVM do kosa8                              |
| `http_envd`      | Envd             | Conecta-se a um daemon Envd remoto existente via HTTP(S)               |
| `websocket_envd` | Envd             | Conecta-se a um daemon Envd via túnel reverso WebSocket                |

## Gerenciamento, conexão e execução

```mermaid
flowchart TB
    Host["Host: prepara o destino (caminho local, contêiner ou VM na nuvem)"] --> Connector["Cria um EnvironmentConnector"]
    Connector --> Exec["Abre a execução via connector.open()"]
    Exec --> Ops["Opera em arquivos, shell e desktop"]
    Ops --> Close["Encerra a execução"]
    Close --> Target["Destino disponível para reutilização"]

    class Host app
    class Connector,Exec,Ops,Close a13n
    class Target store
```

1. **Prepare o destino:** O Host cria um diretório, contêiner ou sandbox na nuvem, ou seleciona um dispositivo cadastrado.
2. **Crie um conector:** `EnvironmentConnector` descreve um destino fixo sem realizar E/S de rede.
3. **Abra uma execução:** `await connector.open()` retorna uma referência para uma `EnvironmentExecution` ativa. Encerrar a execução libera seus recursos e preserva o destino.

## Usar com Harness

Forneça um `EnvironmentSource` que retorne um `EnvironmentConnector` de `ensure_ready()` (veja [Fornecer uma origem](../a13n-harness/environments.md#supply-a-source)), restrinja os caminhos com `EnvironmentMount` se necessário e adicione `DynamicEnvironmentCapability` ao `HarnessBuilder`:

```python
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=model,
    capabilities=(
        DynamicEnvironmentCapability(
            DynamicEnvironmentConfiguration(files_enabled=True, shell_enabled=True)
        ),
    ),
)
# Pass environment=source when calling await executable.run("...", environment=source)
```

## Usar o Envd local

Crie um `LocalEnvdProviderRuntime` gerenciado pelo Host para executar cargas locais com isolamento nativo do sistema operacional, controle de rede de saída ou Computer Use. Veja [Provedores e runtime](providers.md#local-envd-runtime):

```python
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)

runtime = LocalEnvdProviderRuntime(
    executable=resolve_a13n_envd_executable(),
    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(),
)
```

## Reutilizar destinos e gerenciar estado

Persista, sob o controle de concorrência do Host, o `EnvironmentState` que o provedor retorna ao criar ou iniciar o destino. Em execuções posteriores, recrie os conectores a partir desse estado. Ao fim da sessão, pare ou destrua o destino explicitamente. Veja [Ambientes do Service](../a13n-service/environments.md) para conhecer os modelos gerenciados e a orquestração do ciclo de vida.
