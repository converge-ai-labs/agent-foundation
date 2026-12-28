---
title: Escolha por onde começar
description: Compare Service, Harness e Harness UI pelos modelos de execução, pela persistência e pelo público de cada produto para escolher por onde começar.
---

O Agent Foundation tem um núcleo de execução, o **Harness**, e três formas de usá-lo: como SDK integrável a aplicações Python, como ambiente de trabalho interativo para desenvolvimento (**Harness UI**) ou como plataforma de equipe auto-hospedada (**Service**).

Consulte os [casos de uso do a13n](https://a13n.dev/use-cases/) (em inglês) para ver fluxos concretos e os resultados a verificar.

Comece pela opção que corresponde ao que você quer construir ou executar:

| Seu objetivo                                                        | O que você precisa                                                                | Comece aqui                                                        |
| ------------------------------------------------------------------- | --------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| **Implantar uma plataforma de agentes para a equipe**               | Docker Compose e uma chave de API do provedor do modelo                           | [Início rápido do Service](../a13n-service/get-started.md)         |
| **Usar agentes em uma implantação existente da equipe**             | URL do Console, uma conta e permissão `run` no workspace                          | [Usar o Console](../a13n-service/use-platform.md)                  |
| **Chamar agentes gerenciados a partir da sua aplicação**            | URL do Service, chave de API do workspace e um agente salvo                       | [Conectar sua aplicação](../a13n-service/connect-application.md)   |
| **Entregar um fluxo auto-hospedado de agentes na nuvem do cliente** | Acesso à infraestrutura do cliente e contas autorizadas nos provedores de modelos | [Engenharia junto ao cliente](../a13n-service/forward-deployed.md) |
| **Incorporar a execução de agentes à sua aplicação Python**         | Python 3.13 ou superior e `uv` (o guia começa com um modelo offline)              | [Início rápido do Harness](../a13n-harness/getting-started.md)     |
| **Trabalhar com um agente interativo no seu repositório**           | Harness UI e uma assinatura do provedor de modelo ou chave de API                 | [Configurar o Harness UI](../a13n-harness-ui/setup.md)             |

## Compare os modelos de execução

Os três produtos executam agentes com Harness. Cada um divide de um jeito as responsabilidades por identidade, armazenamento e ciclo de vida dos processos:

```mermaid
flowchart TB
    Console["Console"] -->|"Configurar, testar, inspecionar"| Service["Implantação do Service"]
    Client["Sua aplicação"] -->|"SDK ou API HTTP"| Service
    Process["Seu processo Python"]
    Workbench["Harness UI: terminal ou navegador"]
    Service -->|"Workers gerenciados"| Harness["O Harness executa cada agente"]
    Process -->|"SDK no processo"| Harness
    Workbench -->|"Ambiente de trabalho local"| Harness

    class Console,Client,Process,Workbench app
    class Service,Harness a13n
```

| Aspecto                               | Service                                                                      | Harness                                                                               | Harness UI                                                                                     |
| ------------------------------------- | ---------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| **Público principal**                 | Engenharia de plataforma, administração de equipes e equipes de aplicações   | Desenvolvedores Python que criam backends próprios para agentes                       | Desenvolvedores individuais, quem cria as próprias ferramentas e equipes pequenas de confiança |
| **Onde os agentes rodam**             | Processos worker dedicados que obtêm leases de execução no PostgreSQL        | No próprio processo da sua aplicação Python                                           | Na sua máquina ou em um ambiente de execução conectado                                         |
| **Quem gerencia o estado e o acesso** | O Service gerencia organizações, workspaces, RBAC, credenciais e checkpoints | Sua aplicação controla autenticação, autorização e persistência no banco de dados     | Banco de dados SQLite local e configuração YAML compartilhados na instância de confiança       |
| **Quando um cliente se desconecta**   | Os workers continuam as execuções aceitas em segundo plano                   | Sua aplicação controla o cancelamento de tarefas e a execução em segundo plano        | O servidor da WebUI mantém as execuções ativas depois que a aba do navegador fecha             |
| **Interface no navegador**            | **Console** para gerenciar e depurar workspaces de vários tenants            | Seu próprio frontend ou AG-UI via [Stream Protocol](../a13n-stream-protocol/index.md) | **WebUI** com conversas compartilhadas, arquivos, alterações do Git e terminais                |

Para chamar uma implantação ativa do Service a partir do seu produto, instale um **[SDK do Service](../a13n-service/sdks.md)** (Python, TypeScript, Go ou Rust). Para executar agentes dentro do seu próprio processo Python, instale **`a13n-harness`**.

## Use os componentes separadamente

Você também pode usar os pacotes de nível mais baixo do Agent Foundation de forma independente em sistemas Python ou Rust:

| O que você quer fazer                                                                                                                            | Componente e guia                                   |
| ------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------- |
| Ler arquivos, executar comandos do shell e gerenciar processos em diretórios locais, Docker e sandboxes na nuvem                                 | [Ambientes](../environments/index.md)               |
| Aplicar sandbox no nível do sistema operacional e políticas de domínios de saída, usar Computer Use e coletar telemetria de dispositivos via EIP | [Envd](../a13n-envd/index.md)                       |
| Converter eventos de execução do Harness em fluxos AG-UI tipados com reprodução a partir de checkpoints                                          | [Stream Protocol](../a13n-stream-protocol/index.md) |
| Configurar logs estruturados em JSON ou no console para bibliotecas e executáveis                                                                | [Logging](../a13n-logging/index.md)                 |
| Consultar nomes de distribuições PyPI, caminhos de importação Python e aplicações de exemplo executáveis                                         | [Catálogo de pacotes](packages.md)                  |
