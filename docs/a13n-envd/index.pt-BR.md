---
title: Envd
sidebarTitle: Visão geral
description: Daemon de execução nativo em Rust que implementa o Protocolo de Interação com Ambientes (EIP), com isolamento por sandbox do sistema operacional, filtragem de tráfego de saída, Computer Use e telemetria.
---

O Envd executa operações com arquivos e comandos em um computador local ou remoto, ou em um sandbox. Também aplica políticas de isolamento do sistema operacional e de tráfego de saída, permite operar um desktop compartilhado e coleta métricas do dispositivo. Os clientes usam o **Protocolo de Interação com Ambientes (EIP)** via stdio, HTTP(S) ou uma conexão de saída por WebSocket reverso.

Para usar o Envd com um agente, conecte-se por meio dos [provedores de ambiente do Harness](../environments/index.md). Para um aplicativo que chame o EIP diretamente, use o [cliente Python](python-client.md). O Host define as permissões e os limites de implantação; o Envd aplica a política de execução selecionada. Os provedores de ambiente gerenciam os recursos de cada fornecedor e preparam a conexão.

## Por onde começar

| Objetivo                                                  | Guia                                                                                    |
| --------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| Usar o Harness UI                                         | [Permissões de execução no Harness UI](../a13n-harness-ui/environments-and-projects.md) |
| Testar um ambiente EIP local sem modelo                   | [Exemplo com Envd local](#try-local-envd)                                               |
| Instalar um executável nativo compatível                  | [Instalação](installation.md)                                                           |
| Executar um contêiner de desenvolvimento de agentes       | [Imagem de sandbox](sandbox.md)                                                         |
| Operar seu próprio daemon ou transporte EIP               | [Configuração e transportes](configuration.md)                                          |
| Visualizar e controlar um desktop compartilhado           | [Computer Use](computer-use.md)                                                         |
| Restringir os destinos dos comandos e injetar credenciais | [Tráfego de saída da sessão](egress.md)                                                 |
| Diagnosticar problemas de acesso ou métodos indisponíveis | [Limites de execução e solução de problemas](isolation.md)                              |
| Conectar-se por meio de um provedor de ambiente           | [Envd remoto](../environments/remote-envd.md)                                           |
| Implementar um cliente EIP ou um provedor                 | [Cliente EIP em Python](python-client.md)                                               |
| Gerenciar sessões, saídas retidas e resultados incertos   | [Sessões e saídas](operations.md)                                                       |

Para coletar amostras de uso de recursos do dispositivo, verificar se estão atualizadas ou exportá-las via Prometheus ou OTLP, consulte [Monitoramento e métricas](monitoring.md).

## O que o Envd oferece

Consulte os métodos anunciados pela sessão para saber quais operações estão disponíveis na plataforma e com a configuração em vigor:

- Ler, gravar, buscar e transferir arquivos.
- Executar comandos, enviar entradas, coletar saídas e parar processos.
- Inspecionar portas e aguardar sua abertura.
- Observar e controlar um [desktop compartilhado](computer-use.md) quando habilitado.
- Inspecionar resultados e falhas de operações ou cancelar operações em andamento.

```mermaid
flowchart TB
    Host["Host ou provedor de ambiente"] --> Client["Cliente EIP"]
    Client --> Carrier["stdio / HTTP / WebSocket reverso"]
    Carrier --> Daemon["Uma geração do dispositivo"]
    Daemon --> SessionA["Sessão A: cwd fixo"]
    Daemon --> SessionB["Sessão B: cwd fixo"]
    SessionA --> Files["Sistema de arquivos do dispositivo"]
    SessionB --> Files

    class Host app
    class Client,Daemon a13n
    class Files store
```

Um daemon atende um dispositivo com várias sessões. Cada sessão tem um diretório de trabalho fixo e reúne suas próprias operações, processos, saídas, transferências e evidências de execução. As sessões compartilham o sistema de arquivos do dispositivo: o diretório de trabalho não restringe o acesso aos arquivos. Execute cargas que não confiam umas nas outras em ambientes separados por limites impostos pelo Host.

## Testar o Envd local

Execute o [exemplo de provedor de ambiente](../environments/examples.md#local-envd) do repositório para gravar e ler um arquivo por meio de um dispositivo Envd privado. Você precisa de Rust e de `uv` com Python 3.13. O exemplo dispensa modelo e conta na nuvem.

1. Na raiz do repositório, compile o Envd a partir da mesma cópia do repositório que contém o cliente Python.
2. Entre no diretório do projeto de exemplo e instale as dependências nas versões fixadas.
3. Execute o exemplo do Envd local com o binário que você compilou.

```bash
cargo build --locked --package a13n-envd
cd examples/environment-provider
uv sync --locked
uv run environment-provider-example local_envd \
  --executable ../../target/debug/a13n-envd
```

O exemplo inicia um daemon privado via stdio e abre uma sessão. Ele grava e lê `provider-example.txt` e informa se o workspace foi preservado após o encerramento da execução. `LocalEnvdProviderRuntime` encerra o daemon quando o exemplo termina.

Para seguir o mesmo fluxo com um agente, retorne um conector Envd local de um `EnvironmentSource` e habilite `DynamicEnvironmentCapability`, conforme o guia de [integração com Harness](../a13n-harness/environments.md). Defina a identidade, as permissões do sandbox, o tráfego de saída, os diretórios raiz para executáveis, os perfis de shell e os limites em `LocalEnvdLaunchConfiguration` do runtime. Veja [Limites de execução](isolation.md) e [Referências a credenciais da sessão](../environments/remote-envd.md#session-egress-and-credential-references).

## Ciclo de vida e responsabilidade

O Host pode reutilizar uma instância de `LocalEnvdProviderRuntime` em várias execuções. Cada execução abre sua própria sessão e verifica o diretório de trabalho, os métodos necessários e se a sessão está pronta. A sessão só é aberta na execução, não na descoberta. Encerrar ou cancelar uma execução mantém um dispositivo compartilhado saudável disponível para as demais. Cabe a quem gerencia o runtime encerrar o dispositivo. Veja [Ciclo de vida do daemon](configuration.md#lifecycle-and-ownership).

## Tópicos de referência

| Tópico                                                                                        | Guia                                                                                            |
| --------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| <span id="build-the-matching-binary"></span>Compilar o binário compatível                     | [Compilar o binário compatível](installation.md#build-the-matching-binary)                      |
| <span id="install-a-published-binary"></span>Instalar um binário publicado                    | [Instalar um binário publicado](installation.md#install-a-published-binary)                     |
| <span id="isolation-behavior"></span>Comportamento do isolamento                              | [Comportamento do isolamento](isolation.md#isolation-behavior)                                  |
| <span id="minimal-standalone-configuration"></span>Configuração mínima do daemon independente | [Configuração mínima do daemon independente](configuration.md#minimal-standalone-configuration) |
| <span id="enable-commands"></span>Habilitar comandos                                          | [Habilitar comandos](configuration.md#enable-commands)                                          |
| <span id="carrier-profiles"></span>Perfis de transporte                                       | [Perfis de transporte](configuration.md#carrier-profiles)                                       |
| <span id="validate-from-this-repository"></span>Validar a partir deste repositório            | [Validar a partir deste repositório](isolation.md#validate-from-this-repository)                |
| <span id="troubleshooting"></span>Solução de problemas                                        | [Solução de problemas](isolation.md#troubleshooting)                                            |
| <span id="references"></span>Referências                                                      | [Referências](isolation.md#references)                                                          |
