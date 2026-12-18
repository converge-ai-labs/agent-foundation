---
title: Agentes e conversas
description: Entenda como funcionam agentes, threads, execuções, aprovações humanas e estado persistente no Service, no Harness e no Harness UI.
---

O Service, o Harness UI e as aplicações que incorporam o Harness compartilham os mesmos conceitos de execução. Como todos usam o Harness, o que você aprende sobre o processamento de conversas em um produto também se aplica aos demais.

| Conceito                 | Papel no ciclo de vida                                                                                             |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------ |
| **Agente**               | Combina modelo, instruções, ferramentas e recursos para definir como o trabalho é feito.                           |
| **Thread**               | Guarda o histórico de mensagens em ordem e o estado portátil dos recursos de uma conversa.                         |
| **Execução (run)**       | Um turno que processa novas entradas ou retoma a interação depois de uma decisão humana, avançando a thread.       |
| **Ambiente de execução** | Oferece acesso ao sistema de arquivos, ao shell, aos processos ou ao desktop no alvo em que as ferramentas operam. |
| **Memória**              | Preserva conhecimento compartilhado, preferências e anotações entre threads e sessões distintas.                   |

## Escolha um agente

Cada conversa começa com a escolha ou a criação da definição de um agente:

- **Service:** Selecione um agente do workspace no Console ou passe seu `agent_id` à API. Cada alteração de configuração gera uma revisão imutável para que as execuções ativas continuem reproduzíveis. Consulte [Como funcionam as conversas no Service](../a13n-service/core-concepts.md#choose-an-agent).
- **Harness UI:** Selecione um agente da [configuração da instância](../a13n-harness-ui/configuration.md) com `/agent` no terminal ou pelo seletor de agentes na WebUI.
- **Harness (SDK Python):** Crie um `AgentSpec` ou `AgentDefinition` e monte um `ExecutableAgent` reutilizável com `HarnessBuilder` no seu processo Python. Consulte [Agentes e execuções](../a13n-harness/agents-and-runs.md).

## Inicie uma conversa

Ao enviar uma mensagem, o host inicia uma execução em uma thread nova ou existente:

- **Service:** Envie a entrada pelo [Console](../a13n-service/core-concepts.md#start-a-conversation), pelo [SDK do Service ou pela API HTTP](../a13n-service/connect-application.md). Você pode receber eventos em tempo real ou consultar periodicamente o status da execução.
- **Harness UI:** Trabalhe na [TUI](../a13n-harness-ui/everyday-use.md) ou na [WebUI](../a13n-harness-ui/webui.md). As interfaces compartilham o armazenamento local de conversas. Assim, você pode começar no terminal e inspecionar arquivos ou diffs no navegador.
- **Harness (SDK Python):** Chame `await executable.run(...)` para obter o resultado final ou use `async with executable.stream(...)` para consumir eventos em tempo real enquanto o modelo gera texto e chama ferramentas.

## Responda a uma pergunta ou aprove uma chamada de ferramenta

Um agente pode pausar a execução para pedir esclarecimentos ao usuário, solicitar aprovação antes de chamar uma ferramenta sensível ou aguardar o resultado de uma ferramenta executada por um cliente externo:

- **Service:** O Console exibe cartões interativos para [perguntas e aprovações pendentes](../a13n-service/core-concepts.md#answer-a-question-or-approve-a-tool-call). Os clientes da API leem as solicitações em `pending` na execução e enviam o lote completo de respostas a `/resume`.
- **Harness UI:** Os cartões de decisão abrem diretamente no campo de composição da TUI ou na thread da WebUI. Você pode aprovar uma vez, recusar com uma justificativa ou editar os argumentos da ferramenta antes de continuar.
- **Harness (SDK Python):** Configure o [gerenciador de interações](../a13n-harness/human-in-the-loop.md) e a [política de aprovação de ferramentas gerenciadas](../a13n-harness/managed-tools.md) ou persista o `HarnessState` suspenso e retome depois com `DeferredToolResume`.

## Continue mais tarde

O estado da conversa fica separado dos recursos ativos de computação, o que permite retomar threads depois de reiniciar:

- **Service:** Persiste o [histórico da thread](../a13n-service/core-concepts.md#continue-later) no PostgreSQL e os checkpoints das execuções no armazenamento de objetos. As threads podem usar [Memory Spaces](../a13n-service/memory.md) compartilhados.
- **Harness UI:** Salva automaticamente conversas e checkpoints no armazenamento SQLite local. Use `/resume` na TUI ou selecione uma thread salva na WebUI.
- **Harness (SDK Python):** Cada execução retorna um `HarnessState` serializável. Passe o estado para a próxima execução na memória com `previous_state` ou serialize-o em JSON no seu banco de dados para [retomar após reiniciar o processo](../a13n-harness/state-and-resume.md).

## Investigue uma execução

Quando precisar depurar chamadas de ferramentas, consultar o consumo de tokens ou entender como uma execução se recuperou de uma falha:

- **Service:** Agrupa threads relacionadas em uma **sessão**, incluindo tarefas delegadas a subagentes, e acompanha cada **execução** e cada **tentativa** do worker. Abra a tela Debug do Console ou consulte [Como funcionam as conversas no Service](../a13n-service/core-concepts.md#understand-execution-when-you-need-it).
- **Harness UI:** Pressione `Ctrl+O` na TUI para expandir os argumentos completos das ferramentas e os diffs. Use `/usage` e `/subagents` para inspecionar custos e tarefas delegadas, ou veja os traces estruturados.
- **Harness (SDK Python):** Conecte [OpenTelemetry e hooks de observação](../a13n-harness/observation.md) ou converta os fluxos em eventos AG-UI para o frontend com o [Stream Protocol](../a13n-stream-protocol/index.md).

Para conhecer as máquinas de estados internas, a organização do armazenamento, a proteção contra workers com leases antigos e a recuperação em várias camadas, consulte a [arquitetura da plataforma em detalhes](architecture.md).
