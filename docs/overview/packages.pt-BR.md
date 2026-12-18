---
title: Catálogo de pacotes
description: Consulte os nomes das distribuições no PyPI, os caminhos de importação Python, os daemons nativos, os SDKs, os exemplos executáveis e os grupos de lançamento.
---

Use este catálogo para localizar pacotes instaláveis, diretórios de código-fonte e aplicações de exemplo executáveis do Agent Foundation. Se ainda estiver escolhendo um produto para sua arquitetura, consulte [Escolha por onde começar](choose-your-path.md).

## Pacotes Python

Instale as distribuições Python usando os nomes do PyPI com hífen, como `a13n-harness`, e importe seus módulos com sublinhado, como `a13n_harness`.

| Distribuição           | Caminho no repositório          | Finalidade e documentação                                                                                                                                                           |
| ---------------------- | ------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `a13n-harness`         | `packages/a13n-harness`         | [SDK Python para incorporar agentes](../a13n-harness/index.md): composição de agentes, ferramentas, recursos, persistência de estado e provedores de ambiente                       |
| `a13n-stream-protocol` | `packages/a13n-stream-protocol` | [Conversor de fluxos AG-UI](../a13n-stream-protocol/index.md): converte observações do Harness em eventos tipados, com reprodução a partir de checkpoints                           |
| `a13n-harness-ui`      | `packages/a13n-harness-ui`      | [Ambiente de trabalho interativo no terminal e no navegador](../a13n-harness-ui/index.md), também disponível como [aplicação integrável em Python](../a13n-harness-ui/embedding.md) |
| `a13n-envd-client`     | `packages/a13n-envd-client`     | [Cliente EIP para Python](../a13n-envd/python-client.md) que se comunica com sessões do Envd via HTTP, WebSocket ou stdio                                                           |
| `a13n-service`         | `packages/a13n-service`         | [Plataforma de agentes auto-hospedada e multi-tenant](../a13n-service/index.md) com Console, RBAC, Memory Spaces, agendamentos e workers com execução durável                       |
| `a13n-logging`         | `packages/a13n-logging`         | [Configuração de logs estruturados](../a13n-logging/index.md) para bibliotecas e executáveis                                                                                        |

A camada portátil de execução de [Ambientes](../environments/index.md) vem no `a13n-harness` e funciona tanto em hosts de agentes quanto em scripts Python independentes.

## Daemon nativo (Envd)

O **Envd** (`crates/a13n-envd`) é um daemon de execução escrito em Rust. Ele oferece operações com arquivos, comandos do shell, processos em segundo plano, fluxos de saída retidos, Computer Use para controle de desktop e telemetria do dispositivo por meio do Environment Interface Protocol (EIP).

- Para hosts independentes ou remotos: [instale o daemon](../a13n-envd/installation.md), [configure o sandbox e as políticas de rede de saída](../a13n-envd/configuration.md) e conecte-se com o [cliente Python](../a13n-envd/python-client.md).
- No Harness e no Harness UI: selecione o provedor `local_envd` para usar o sandbox do sistema operacional no host local. O Harness UI pode baixar automaticamente o binário `a13n-envd` da versão correspondente.

## SDKs do Service e CLI remota

Conecte sua aplicação a uma implantação ativa do Service com as bibliotecas cliente oficiais para Python, TypeScript, Go ou Rust. Para operar workspaces pelo terminal, use `a13n-service-cli`, publicada a partir do repositório do SDK Rust.

- Consulte [SDKs e CLI](../a13n-service/sdks.md) para instalar e executar os primeiros exemplos em cada linguagem.
- Consulte a [referência da API HTTP do Service](../a13n-service/api-reference/index.md) para os esquemas completos dos endpoints.

## Aplicações frontend

| Caminho no repositório          | Finalidade                                                                                                            |
| ------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `frontend/apps/a13n-console`    | Interface do Service no navegador (**Console**), para gerenciar workspaces, usar o Agent Composer e depurar execuções |
| `frontend/apps/a13n-harness-ui` | Interface do Harness UI no navegador (**WebUI**), com conversas, árvores de arquivos, diffs do Git e modo de voz Live |
| `frontend/packages/a13n-ui`     | Biblioteca compartilhada de componentes React, tokens de design e recursos de marca                                   |
| `frontend/apps/a13n-docs`       | Site de documentação em Fumadocs, publicado a partir de `docs/` e `proto/a13n-service/openapi.json`                   |
| `frontend/apps/a13n-site`       | Página pública inicial e blog técnico                                                                                 |

Os assets já compilados do Console e da WebUI vêm nos wheels e nas distribuições de código-fonte Python do `a13n-service` e do `a13n-harness-ui`. É possível executar ambas as aplicações sem instalar o Node.js. Para trabalhar no código-fonte do frontend, consulte [`frontend/README.md`](https://github.com/converge-ai-labs/agent-foundation/blob/main/frontend/README.md).

## Projetos de exemplo executáveis

Encontre aplicações completas e independentes em [`examples/`](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/README.md):

| Projeto de exemplo                                                                                                                | O que demonstra                                                                                 |
| --------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| [Aplicação de agente](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/agent-app/README.md)                | Streaming offline em vários turnos, persistência de estado em JSON e retomada após reiniciar    |
| [Provedores de ambiente](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/environment-provider/README.md)  | Ciclo de vida dos alvos Direct Local, Local Envd e Docker, com operações de arquivos e comandos |
| [Recursos e plugins](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/plugins/README.md)                   | Recursos personalizados, plugins do Harness e de provedores de ambiente e extensões de execução |
| [Plugin de provedor instalado](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/provider-plugin/README.md) | Empacotamento de um provedor de ambiente próprio e descoberta por pontos de entrada do Python   |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/mcp-apps/README.md)                             | Criação de um servidor MCP via stdio que renderiza um widget interativo no navegador            |

Para outros scripts que usam ambientes na nuvem ou em contêineres, consulte [Exemplos executáveis de ambientes](../environments/examples.md).

## Grupos de lançamento e compatibilidade entre versões

Os componentes são publicados em grupos de lançamento coordenados:

| Grupo de lançamento               | Contrato de versionamento                                                                                                                                 |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Harness e Stream Protocol**     | Saem sempre juntos com a mesma versão exata. `a13n-stream-protocol` fixa essa versão de `a13n-harness`.                                                   |
| **Envd e `a13n-envd-client`**     | Saem sempre juntos com a mesma versão exata nos binários Rust, nas imagens de contêiner e no cliente Python.                                              |
| **Service, Harness UI e Logging** | Têm lançamentos independentes. Nos metadados dos pacotes, fixam versões revisadas do grupo Harness e definem intervalos compatíveis para as dependências. |

Para contribuir com código ou entender como o repositório se divide, consulte o [guia de contribuição](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md) e a [especificação do modelo do repositório](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md).
