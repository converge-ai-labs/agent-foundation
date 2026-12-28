---
title: O que é Harness Engineering?
description: Um agent harness controla o que o modelo vê, quais ações são executadas e como o trabalho é retomado. Acompanhe uma publicação pelo ciclo do modelo, pela revisão de chamadas de ferramentas, pelos checkpoints e pela avaliação.
date: '2026-12-18'
authors: [a13n team]
---

Um **agent harness** é o software que chama o modelo em loop, fornece contexto, intermedeia ações e mantém o estado de uma decisão para a próxima. **Harness Engineering** é o trabalho de projetar essas condições de execução e medir como elas afetam a capacidade do agente de concluir uma tarefa.

Imagine um agente que publica um pacote. Antes de acionar a ferramenta de publicação, ele precisa conhecer o procedimento de release. Durante o upload, precisa de acesso ao registry certo. Se houver um timeout, precisa descobrir se a versão já foi publicada. Cada requisito entra em jogo em um ponto diferente do ciclo. Incluir os três no prompt de sistema orienta o modelo. O harness e a aplicação que o hospeda decidem o que de fato acontece.

## Anatomia de um agent harness

A cada chamada ao modelo, o harness reúne as instruções, o histórico relevante e as definições das ferramentas disponíveis. O modelo pode responder com uma proposta de ação. O runtime valida os argumentos, aplica a política, executa a chamada autorizada e devolve o resultado ao modelo para embasar a próxima decisão. O ciclo também pode terminar com uma saída validada, pausar para aguardar uma resposta ou parar por causa de um limite ou de uma falha.

No [a13n-harness](/docs/a13n-harness/), três estruturas têm ciclos de vida diferentes:

| Estrutura      | Ciclo de vida                             | No agente de publicação                                                                    |
| -------------- | ----------------------------------------- | ------------------------------------------------------------------------------------------ |
| `AgentSpec`    | Definição reutilizável                    | Instruções, escolha do modelo e limites de uso                                             |
| `RunBindings`  | Fornecida pelo host para cada execução    | Ambiente de execução, skills selecionadas e integrações ativas                             |
| `HarnessState` | Estado portátil para continuar uma thread | Histórico de mensagens, estado das capacidades e estado do ambiente definido pelo provedor |

Essa distinção importa quando as permissões mudam no meio da tarefa. Uma pessoa da equipe de engenharia pode aprovar o build e revogar o acesso ao registry antes da próxima execução. O agente deve lembrar qual artefato gerou e, para publicá-lo, precisa de uma permissão válida naquele momento.

O exemplo abaixo passa o estado entre dois turnos concluídos com sucesso, usando um executável já construído e dois conjuntos de bindings fornecidos pelo host. A serialização e a leitura de volta do JSON marcam os pontos em que o host salvaria e recuperaria um checkpoint.

```python
from a13n_harness import HarnessState

first = await executable.run("Inspect the release candidate.", bindings=build_bindings)
first.output_or_raise()
saved = first.state.model_dump_json()

second = await executable.run(
    "Check whether this version is already in the registry.",
    previous_state=HarnessState.model_validate_json(saved),
    bindings=inspection_bindings,
)
assert first.thread_id == second.thread_id
assert first.run_id != second.run_id
```

O [início rápido offline](/docs/a13n-harness/getting-started/) executa esse ciclo de dois turnos com um modelo determinístico. Para interfaces em tempo real, o [a13n-stream-protocol](/docs/a13n-stream-protocol/) converte observações como trechos incrementais de texto e chamadas de ferramentas em eventos AG-UI. O navegador pode mostrar que um upload começou enquanto o host ainda aguarda a confirmação do resultado.

| Falha observada                                          | Camada do harness          | Como verificar                                                                         |
| -------------------------------------------------------- | -------------------------- | -------------------------------------------------------------------------------------- |
| A publicação aponta para o registro errado.              | Prompt e contexto          | Confira as regras de publicação e o destino resolvido na requisição enviada ao modelo. |
| Uma execução restrita ao build propõe publicar.          | Autorização de ferramentas | Confira a negativa e confirme que o registro não recebeu o pedido de publicação.       |
| O worker para depois que o registro aceita a publicação. | Checkpoint e recuperação   | Consulte a versão e o hash do artefato no registro antes de tentar de novo.            |

## Direcione a atenção do modelo no momento da decisão

A engenharia de contexto determina o que chega ao modelo. Dois custos importam: quanto da janela a entrada ocupa e quanto material irrelevante o modelo precisa filtrar para tomar a decisão. Mesmo em cache, um catálogo ocupa espaço no contexto. E até um resumo conciso de um build com falha pode deixar de fora a única linha que aponta para a arquitetura de destino errada.

Mantenha o nome, a versão e o digest do artefato, além da verificação que falhou, no contexto da decisão atual. Deixe o log completo do build disponível para uma consulta pontual. Se a biblioteca de procedimentos for grande, separe as skills vinculadas à execução daquelas que aparecem nas instruções iniciais.

Uma skill de publicação pode declarar um gatilho de comando em `SKILL.md`. Por exemplo, esta regra corresponde ao comando `site-cli publish` de uma CLI ilustrativa:

```yaml
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
```

Se o modelo propuser esse comando sem ter lido a skill, o Harness pausa a chamada antes de executá-la. O modelo pode ler o procedimento, conferir o destino e ajustar os argumentos. A [injeção de skills sob demanda](/blog/pt-BR/just-in-time-skill-injection/) reduz o prompt inicial e deixa o trabalho de leitura para a primeira vez que o gatilho dispara. Um gatilho amplo demais, que carrega uma dúzia de procedimentos, só desloca o problema de atenção para o momento da chamada da ferramenta.

Outro problema aparece quando quem escreveu um patch também o revisa. Compactar o histórico de quem fez a mudança preserva as premissas que orientaram o patch. Uma revisão independente pode partir do contrato, do diff e das evidências dos testes. O artigo sobre [como separar o contexto de trabalho dentro de um repositório](/blog/pt-BR/partitioning-attention-in-one-repository/) descreve como usamos conversas independentes no [Harness UI](/docs/a13n-harness-ui/) para fazer essa separação.

## Dê à ferramenta apenas as permissões de que ela precisa

Um procedimento de release pode instruir o modelo a verificar a URL do registry. A ferramenta determina quais argumentos são válidos. O host decide se a chamada exige aprovação. O [ambiente de execução](/docs/environments/) determina quais arquivos e destinos de rede o comando consegue acessar de fato.

Suponha que o build execute scripts de pacote vindos de um pull request. Revisar com cuidado a chamada de publicação oferece pouca proteção se esses scripts já tiverem acesso ao token de publicação. Execute o build sem essa credencial. Passe o artefato revisado e seu digest para uma etapa separada de publicação. Em implantações Linux compatíveis, o [controle de rede de saída do Envd](/docs/a13n-envd/egress/) pode injetar um segredo em uma requisição HTTPS aprovada, fora do processo que executa o comando.

Resta saber o que o endpoint autorizado aceita. Uma regra de destino pode liberar o acesso a um registry que hospeda muitos pacotes. Restrinja a credencial à operação pretendida e verifique a identidade do pacote antes de enviar a requisição.

## Retome a conversa e verifique o efeito da operação

A ferramenta de publicação envia um upload. O registry o aceita. O worker cai antes que o resultado da ferramenta seja salvo em um checkpoint durável. O worker que assume a tarefa encontra uma chamada sem resposta, exatamente como encontraria se a requisição nunca tivesse saído da máquina.

> A ausência de um resultado mostra o que o agente sabe. Ela não diz o que o registry gravou.

O Harness usa a declaração `recovery_retryable()` da ferramenta e a política de retomada para decidir quais chamadas sem resposta pode repetir com as permissões vigentes. Se uma publicação for interrompida, consulte o registry pelo nome e pela versão do pacote. Se o digest corresponder, registre o sucesso. Se for diferente, pare e resolva o conflito. Se o registry não der uma resposta conclusiva, mantenha o resultado em aberto.

O host é responsável por [salvar checkpoints duráveis](/docs/a13n-harness/state-and-resume/). Uma aplicação de processo único pode salvar o estado ao fim de um turno. Em uma aplicação com vários workers, o host também precisa impedir que um worker com estado desatualizado sobrescreva um progresso mais recente e salvar as aprovações pendentes junto ao estado a que se referem. [Do harness à aplicação de agentes](/blog/pt-BR/from-harness-to-agent-app/) mostra como essa divisão de responsabilidades se aplica ao [Service](/docs/a13n-service/).

## Avalie o ciclo completo

Um harness de avaliação dá ao agente um estado inicial, um orçamento e um meio independente de avaliar o resultado. Na tarefa de publicação, injete a falha depois que o registry gravar o upload e antes que a ferramenta devolva a resposta. Após a retomada, inspecione o registry e o log de requisições. Mesmo com a resposta final correta, uma segunda tentativa de upload deve fazer o teste falhar.

Varie uma condição por vez. Com as mesmas tarefas e o mesmo modelo, compare o carregamento das skills logo no início com o carregamento por gatilho. Registre a taxa de sucesso das tarefas, os tokens de entrada, a latência até a primeira ação útil e as chamadas pausadas para revisão. Inclua tarefas que nunca chegam a publicar: elas pagam o custo inicial do catálogo sem aproveitar seus benefícios.

Duas avaliações publicadas mostram por que o escopo da medição deve aparecer junto ao resultado:

- O [Terminal-Bench 4.0](/blog/pt-BR/terminal-bench-4-benchmark/) registrou 36 sucessos em 62 tarefas com o GPT-6.1 Sol. A estimativa de custo de inferência usou as 61 tarefas com registros oficiais de uso completos e as premissas do Codex sobre acertos de cache por tarefa.
- O [FrontierHarness Eval](/blog/pt-BR/frontierharness-eval-kimi-k3/) registrou 21 sucessos em 30 tarefas selecionadas com o Kimi K3. Três execuções locais do DeepSWE passaram de 3.600 segundos, um limite visível nos dados de referência. A escolha das fases incluídas na medição do tempo afeta a comparação.

Para o agente de publicação, o teste de regressão mais útil talvez seja um único upload interrompido. Ele obriga a explicitar de onde vêm as permissões, o que sobrevive a uma falha e qual observação basta para declarar sucesso.

O [ambiente de trabalho para agentes de programação (em inglês)](/use-cases/coding-agent-workbench/) aplica as mesmas verificações a um fluxo de trabalho em um repositório.
