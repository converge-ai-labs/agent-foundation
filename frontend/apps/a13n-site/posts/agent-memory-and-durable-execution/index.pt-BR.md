---
title: Memória de agentes e execução durável
description: Acompanhe a recuperação de um worker a partir de um checkpoint, reconstrua a tela e decida o que vai no contexto, nas notas da sessão ou na memória compartilhada.
date: '2026-12-18'
authors: [a13n team]
---

Um agente passa duas horas investigando uma falha de build. Ele abre uma issue, e o worker cai antes de salvar o número. Quando o worker substituto assume, a conversa diz «Vou abrir a issue». No sistema de issues, ela já existe. Em qual registro o agente deve confiar?

A resposta está no sistema de issues. O checkpoint indica de onde o worker pode retomar o trabalho. A memória do agente pode explicar como a equipe abre issues. Cada registro responde a uma pergunta diferente e pode estar atualizado mesmo quando os outros não estão.

## Acompanhe a falha a partir do checkpoint

No [Service](/docs/a13n-service/), uma execução é um trabalho aceito em uma thread. Cada tentativa é a vez de um worker executar esse trabalho. Imagine que o worker tenha uma concessão renovável (*lease*) e que aconteça o seguinte:

1. O worker A confirma um checkpoint com as evidências da falha. Depois disso, o sistema de issues aceita a solicitação de abertura.
2. A envia outro objeto de estado com o resultado, mas perde a concessão antes de confirmar o novo ponteiro do checkpoint.
3. Após a recuperação da tentativa expirada, o worker B pode assumir a mesma execução se ainda houver tentativas disponíveis e ela não tiver sido cancelada. B lê o último checkpoint **confirmado**. As evidências estão lá, mas o número da issue não.
4. A volta e tenta publicar seu estado mais recente. O banco de dados rejeita a gravação do worker cuja concessão expirou.

Esse mecanismo é o [*lease fencing*](/docs/a13n-service/architecture/). Cada tentativa envia o estado para uma nova chave no armazenamento de objetos. Uma transação curta no PostgreSQL verifica a concessão ativa antes de atualizar o ponteiro. Assim, o worker anterior pode até concluir o envio, mas não sobrescreve o estado de B. Buscar o arquivo mais novo diretamente no armazenamento contornaria essa proteção.

O sistema de issues fica fora dessa transação. Atribua à operação uma identidade estável, por exemplo a combinação de repositório, commit com falha e nome do teste. Se o serviço de destino aceitar uma chave de idempotência, use-a. Caso contrário, inclua a identidade na issue e procure por ela antes de tentar de novo. Se a busca tiver consistência eventual, a ausência de resultados logo após um timeout deixa o desfecho em aberto. Confirme o resultado com o sistema de issues ou peça uma revisão antes de fazer outra gravação.

A [recuperação de ferramentas do Harness](/docs/a13n-harness/state-and-resume/) pode repetir chamadas sem resposta declaradas seguras sob a política de recuperação selecionada e as permissões vigentes. Para decidir se uma chamada admite essa declaração, teste a falha **depois** que a gravação remota dá certo e **antes** de salvar o resultado. É nesse intervalo que pode surgir uma duplicata.

## Recupere a tela separadamente

Agora, suponha que só o navegador tenha desconectado. Enviar a mensagem original outra vez seria pedir a execução de mais trabalho. Quem está acompanhando precisa reconstruir a visualização de um trabalho que pode ter continuado durante toda a queda.

| O que parou?                     | O que recuperar                            | O que verificar                         |
| -------------------------------- | ------------------------------------------ | --------------------------------------- |
| Conexão do navegador             | Tela atual e itens salvos                  | Stream da sessão e status da execução   |
| Processo do worker               | Execução a partir do checkpoint confirmado | Tentativas com o mesmo ID de execução   |
| Execução à espera de uma decisão | Uma execução sucessora com as respostas    | Chamadas pendentes e recibo da retomada |

Uma aplicação que usa o [Stream Protocol](/docs/a13n-stream-protocol/) diretamente pode salvar os itens exibidos e o estado do parser na mesma posição. [`DisplayFold.restore(snapshot)`](/docs/a13n-stream-protocol/replay/) reconstrói a tela. Passe a ele exatamente a parte do stream que vem depois da posição salva. Repetir um único delta de texto pode duplicar parte de uma frase. Pular um pode deixar incompleto um argumento de ferramenta.

O [stream de sessão do Service](/docs/a13n-service/stream-and-read-results/) trata a reconexão de outro jeito. Cada conexão começa com o estado atual. Descarte visualizações incompletas, substitua o intervalo correspondente ao receber `items` e deixe um novo frame `items` reparar um `gap`. Busque os itens salvos das execuções que terminaram enquanto você estava offline. Para descobrir o número da issue, consulte o resultado da execução e o sistema de issues. Mesmo uma tela reconstruída com perfeição pode terminar em «Vou abrir a issue».

## Escolha o que a próxima chamada ao modelo precisa receber

Duas horas de logs de build podem esconder as poucas linhas que importam. No início de uma nova chamada ao modelo, o contexto útil talvez seja o commit que falhou, a reprodução mínima, um link para o log e uma nota de que a abertura da issue segue sem confirmação. Guarde o log original em um lugar que o próximo worker consiga acessar. O substituto pode ter outro [ambiente de execução](/docs/environments/) e não ter acesso ao disco local de A.

Aqui, a engenharia de contexto tem duas partes. A **projeção** escolhe o que mostrar ao modelo nessa chamada. A **compactação** substitui parte do histórico da conversa por um relato mais curto. O Harness pode manter tarefas estruturadas e notas no `HarnessState` durante a compactação. Deixe «confirmar o número da issue» na lista até que alguém consiga informar o número.

### E se o resumo chegar atrasado?

Imagine que o processo em segundo plano comece a resumir as mensagens 1 a 40. Enquanto ele trabalha, uma pessoa da equipe acrescenta a mensagem 41: «A branch de release tem uma reprodução diferente». Substituir o histórico inteiro pelo resumo descartaria essa correção.

O Harness registra o tamanho e o hash do prefixo que está sendo resumido. Ao aplicar um resultado compatível, substitui esse prefixo e mantém as mensagens posteriores. Se o prefixo mudou, o Harness descarta a substituição desatualizada. O [guia de contexto](/docs/a13n-harness/context/) explica o papel do host na entrega do resumo pronto. Para procedimentos que só importam em uma chamada específica, a [injeção de skills sob demanda](/blog/pt-BR/just-in-time-skill-injection/) mantém as instruções operacionais fora das chamadas anteriores.

## Decida quem deve se lembrar do resultado

«O build 82 falhou» e «Os builds de release usam a suíte de testes de compatibilidade» interessam a públicos diferentes. O primeiro fato pertence à investigação. O segundo pode poupar uma hora à próxima pessoa da equipe, desde que alguém confirme a quais branches ele se aplica.

### File Memory e Session Memory

A [File Memory](/docs/a13n-harness/memory/) dá ao agente uma árvore nomeada de arquivos de texto com edição condicionada à versão. Uma aplicação pode montar a mesma árvore em várias threads. No Service, uma memória de arquivos independente pode ser vinculada às threads selecionadas. Se outra pessoa ou processo alterar um arquivo depois que você o leu, leia a nova versão e reconcilie a edição.

A opção **Session memory** do Service define quais [Memory Spaces](/docs/a13n-service/memory/) a sessão usa e com que nível de acesso. Cada espaço usa uma memória de arquivos. Uma execução comum vê `global/` e sua própria subárvore `sessions/{session_id}/`. Um fork na mesma sessão pode trabalhar a partir dessas notas. Outra sessão que use o mesmo espaço vê as orientações compartilhadas e as notas dela própria.

Nesta investigação, guarde a reprodução e a URL confirmada da issue nas notas da sessão. Mantenha `global/MEMORY.md` curto: inclua um link para o guia de testes de release que documenta a regra da branch e sua origem. Um organizador de memória pode analisar as notas de várias sessões e propor alterações em uma árvore candidata. Revise o diff antes de aplicar as mudanças. Uma única falha intermitente dificilmente justifica uma regra permanente.

## Passe adiante uma decisão com evidências

O [Coordinator do Harness UI](/docs/a13n-harness-ui/webui/) pode dividir uma investigação longa entre threads independentes de workers. Esses workers são agentes com conversas separadas. Já um worker do Service que assume uma tentativa com uma concessão é um processo de execução. A diferença importa na hora de definir quem responde pela issue.

Dê a reprodução a um agente e a comparação entre branches a outro. Deixe a abertura da issue com um único responsável. Peça a cada worker um resultado que o Coordinator possa conferir na fonte:

> No commit c18, `test_export` falha na branch de release. O mesmo teste passa em c17. O build 82 contém o log da falha. O sistema aceitou a solicitação de abertura, mas não consegui confirmar o número. Procure uma issue existente antes de abrir outra.

Assim, o Coordinator pode resolver uma pendência sem refazer duas horas de investigação. [Como dividir a atenção em um único repositório](/blog/pt-BR/partitioning-attention-in-one-repository/) detalha essa divisão de trabalho.

Um bom exercício de recuperação termina com três verificações independentes: há uma única issue no sistema, o resultado salvo da execução aponta para ela e uma nova sessão conhece a regra de release sem herdar as tarefas pendentes do incidente anterior.
