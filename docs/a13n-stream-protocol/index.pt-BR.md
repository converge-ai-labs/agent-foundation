---
title: Stream Protocol
sidebarTitle: Visão geral
description: Converta observações da execução do Harness em um fluxo de eventos AG-UI tipados para o frontend, preservando os detalhes da execução.
---

O **Stream Protocol** converte observações internas da execução no Harness em eventos tipados do padrão AG-UI. Ele conecta o ciclo de execução dos agentes no backend às interfaces interativas no frontend, com streaming token a token, deltas de raciocínio, linhas do tempo de chamadas de ferramentas e dados estruturados ao fim da execução.

## Comece aqui

Se você está criando uma interface de chat interativa, um painel em tempo real ou um cliente desktop personalizado, siga este fluxo de integração:

1. [Início rápido do Stream Protocol](getting-started.md): associe um `HarnessAguiObserver` a uma execução do Harness e leia os eventos AG-UI resultantes.
2. [Referência de eventos](events.md): conheça todos os tipos de eventos do fluxo, como trechos de texto, etapas de raciocínio, chamadas de ferramentas e transições de estado.
3. [Reprodução e resiliência](replay.md): reproduza sequências de eventos anteriores a partir de checkpoints para atualizar clientes que se reconectam pelo navegador.
4. [Referência da API](api-reference.md): consulte os modelos de eventos do Pydantic, as assinaturas dos serializadores e as restrições dos esquemas.

| Etapa                             | O que você vai implementar        | Como verificar                                                                  |
| :-------------------------------- | :-------------------------------- | :------------------------------------------------------------------------------ |
| **Streaming básico**              | Fluxo do agente em um único turno | Confira o recebimento de `RUN_STARTED`, `TEXT_MESSAGE_CONTENT` e `RUN_FINISHED` |
| **Linha do tempo de ferramentas** | Fluxo de chamadas de funções      | Observe `TOOL_CALL_START`, os deltas dos argumentos e `TOOL_CALL_END`           |
| **Reprodução do estado**          | Reconexão do cliente              | Retome o fluxo a partir de qualquer número de sequência de evento               |

## Instalação

O Stream Protocol é publicado como `a13n-stream-protocol` junto com o Harness:

```bash
uv add a13n-stream-protocol
```

O Stream Protocol exige a versão exata correspondente de `a13n-harness` para garantir a compatibilidade binária dos esquemas.

## Um observador por execução

Crie um novo observador para cada execução lógica. O observador acompanha o ciclo de vida da execução, converte os eventos internos de forma determinística e em ordem estritamente crescente de sequência, e encerra o processamento quando a execução chega a um estado terminal.

## Responsabilidades por camada

O Stream Protocol delimita as responsabilidades entre a execução e a serialização:

| Camada                         | Responsabilidade                                                                                                      |
| :----------------------------- | :-------------------------------------------------------------------------------------------------------------------- |
| **Motor do Harness**           | Executa a lógica do agente, coordena os modelos e gerencia as chamadas de ferramentas                                 |
| **Observador Stream Protocol** | Intercepta observações internas e as converte em eventos do padrão AG-UI                                              |
| **Transporte do host**         | Serializa eventos via Server-Sent Events (SSE), WebSockets ou gRPC                                                    |
| **Cliente frontend**           | Interpreta os quadros de eventos recebidos e renderiza o texto com sua formatação, os blocos de raciocínio e os diffs |

## Próximos passos

- Siga o [início rápido](getting-started.md) para implementar seu primeiro observador de eventos em streaming.
- Consulte os [esquemas de eventos](events.md) para criar componentes web que exibem barras de progresso das ferramentas.

## Migração para o AG-UI 1.0

Se você está migrando de versões preliminares do protocolo, confira as principais melhorias do AG-UI 1.0:

- **Streaming unificado de deltas:** o conteúdo textual, os tokens de raciocínio interno e os argumentos das ferramentas seguem o mesmo formato de envio em partes.
- **Numeração estritamente crescente:** cada evento emitido traz um contador `seq` crescente, o que permite reconciliar eventos no cliente.
- **Atribuição auditável das execuções:** as execuções filhas de subagentes fazem referência explícita à execução pai, o que facilita a visualização de threads aninhadas.

## Tópicos de referência

- [Especificação da API](api-reference.md)
- [Ciclo de vida da sequência de eventos](events.md)
- [Protocolo de reconexão e reprodução](replay.md)
