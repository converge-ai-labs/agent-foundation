---
title: Execute e depure um agente no Console
description: Teste agentes do workspace no Console, crie ramificações em conversas, responda a pedidos de aprovação de ferramentas e inspecione traces de execução e custos de tokens.
---

Use este guia se sua equipe já opera o Service. Você precisa da URL do Console, de uma conta e de permissão para executar um agente. Envie uma solicitação, continue na mesma thread e veja onde inspecionar a execução ou criar uma ramificação. Para implantar o Service, comece pelo [início rápido](get-started.md). O Console é a aplicação do Service. O Harness UI é uma interface de trabalho independente.

## Entre no Console

1. Abra a URL do Console fornecida pelo administrador.
2. Entre com sua conta ou aceite um convite e cadastre-se.
3. Selecione o workspace da equipe.

O papel **runner** permite executar agentes. O papel **builder** também permite criar recursos. As permissões da organização e do workspace valem para o workspace selecionado. Peça a um administrador o acesso de que precisa e consulte [Papéis](identity.md#roles).

Se o workspace ou o agente não aparecer, informe ao administrador seu e-mail de login, o nome do workspace e qual agente deseja executar. Peça para ele conferir suas permissões no workspace.

Para mudar o idioma da interface, abra o menu de usuário e selecione **Language → Display language**. A opção **System** usa o idioma do navegador quando há suporte, e o inglês nos demais casos. A escolha fica salva neste navegador.

## Teste um agente

1. Abra **Sessions → New session** e selecione **Choose an agent**.
2. Envie uma solicitação adequada à finalidade do agente. Para um agente de uso geral, experimente: `Turn these notes into two next steps: draft ready; review pending; release planned for Friday.`
3. Leia a resposta à medida que ela chega. Chamadas de ferramentas e raciocínio podem aparecer junto com a resposta.
4. Em seguida, envie `Make the first step more specific.` A mesma thread mantém o histórico da conversa.

Enquanto o agente trabalha, envie orientações para a execução atual ou abra **Run options**, ao lado do botão de anexar, para preparar a próxima. Depois que a execução atual terminar, envie outra mensagem para usar essas opções.

Para voltar mais tarde, abra **Sessions** e selecione **Continue thread**. Se a sessão tiver mais de uma thread principal, escolha a que deseja abrir. A busca pelo ID da thread abre a thread exata. Use **Chat** para continuar a conversa e **Debug** para inspecionar a execução.

### Converse por voz com um agente

Em **Sessions**, escolha um agente cujo modelo principal seja de tempo real ou selecione um modelo de tempo real nas opções de execução. Selecione **Start voice chat** e autorize o acesso ao microfone. Durante a chamada, você pode falar, digitar, anexar imagens se o modelo aceitar ou responder a pedidos de aprovação de ferramentas. Selecione **End call** para salvar a conversa e voltar à thread. Para continuar com uma execução normal por texto após a chamada, escolha um modelo que não seja de tempo real. Para integrar aplicações, consulte a [API em tempo real (alfa)](realtime.md).

## Crie uma ramificação da conversa

Crie uma ramificação para explorar outro caminho e preservar a conversa original:

1. Escolha **Create branch from here** abaixo de uma resposta ou **Create branch** ao lado de uma execução em **Debug**.
2. Digite a primeira mensagem da nova ramificação, como `Explore a plan that postpones the release by one week.`
3. Confira o ambiente selecionado e escolha **Create branch and send**.

A ramificação fica na mesma sessão e usa a versão do agente e as opções da execução selecionada. Troque de thread pelo cabeçalho. O link de origem leva à execução exata da qual a ramificação herdou o histórico.

Você precisa ter permissão de execução, e a execução selecionada já deve ter parado. É possível partir de uma execução em espera: a nova ramificação nega as aprovações pendentes e marca as chamadas sem resposta como falhas, enquanto a original continua em espera. Uma execução com falha ou cancelada fornece seu último checkpoint salvo. Assim, o trabalho ainda não salvo pode ficar de fora.

Por padrão, as duas threads compartilham os ambientes de arquivos e a memória. Para começar com um ambiente de arquivos limpo, selecione **Environment options → Use a new environment**. Essa opção parte do ambiente padrão do agente, quando configurado, mantém a memória compartilhada e começa sem os arquivos anteriores.

## Crie seu próprio agente

Com acesso de builder ou administrador, use o [Agent Composer](agent-composer.md) para descrever o agente e revisar a configuração proposta. Para configurar manualmente:

1. Confira se há um modelo disponível em **Models** ou [adicione um](get-started.md#add-a-model).
2. Abra **Agents → Create manually**, dê um nome ao agente, escolha o modelo e insira `Turn project notes into short, concrete next steps.` nas instruções.
3. Selecione **Create agent** e, depois, **Try agent**.
4. Envie as notas de [Teste um agente](#try-an-agent), leia a resposta e ajuste as instruções se necessário.

Depois de editar, selecione **Save changes**. Cada alteração de configuração cria uma revisão em **Versions**. Novas execuções usam a versão salva por padrão. Execuções em andamento e retomadas após aprovação mantêm a versão original, e mensagens vinculadas explicitamente a uma versão preservam essa escolha. Consulte a [seleção de revisão](agents-and-runs.md#agents) antes de alterar um agente usado por uma aplicação.

Para usar o agente em uma aplicação, abra a opção **Connect to app** no menu dele. Use o ID do agente e a URL do Service que aparecem na tela e siga o [guia de integração](connect-application.md).

Adicione [ferramentas](tools.md), [skills](skills.md) ou [subagentes](agent-configuration.md#subagents) à medida que a tarefa exigir.

## Oriente o trabalho

| Situação                                          | Ação                                                                                                                                                                                                                                                              |
| ------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| O agente faz perguntas ou pede aprovação          | Responda a cada pergunta e selecione **Approve once** ou **Deny** em cada pedido de aprovação. Preencha todos os itens pendentes e selecione **Submit responses**. A execução prossegue após o aceite do lote. Mensagens comuns não encerram a espera.            |
| Você precisa redirecionar o trabalho em andamento | Envie outra mensagem enquanto a execução estiver ativa ou interrompa a execução atual.                                                                                                                                                                            |
| A tarefa precisa de arquivos ou comandos          | Selecione um ambiente em **Run options** ou defina um [modelo de ambiente](environments.md#templates) como padrão do agente.                                                                                                                                      |
| Várias conversas precisam do mesmo conhecimento   | Selecione [Memory Spaces](memory.md#memory-spaces) nos padrões do agente ou no controle **Memory** da sessão. Use [montagens independentes](standalone-memory.md#mount-a-memory-on-a-thread) para armazenamentos de arquivos ou memórias de registros existentes. |

## Inspecione uma resposta

Selecione **Inspect execution** em **Sessions** ou abra a conversa em **Debug**. Comece pela pergunta que você quer responder:

| Pergunta                               | Onde olhar                                                                                                                                                                                                                                                                                                                         |
| -------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Por que a execução falhou?             | Abra os detalhes da execução e inspecione a falha. Se necessário, compartilhe o ID da execução com o administrador. Veja [solução de problemas](monitoring.md#troubleshoot-a-request-or-run).                                                                                                                                      |
| Qual configuração gerou essa resposta? | No **Chat**, selecione o modelo. Em **Debug**, selecione **Agent** ou **Configuration**. A visualização é somente leitura e combina a versão do agente usada na execução com os ajustes específicos daquela execução. As seções alteradas aparecem como **Overridden**. Edições posteriores no agente não mudam essa visualização. |
| Quanto custou a conversa?              | Selecione o custo da sessão no cabeçalho de **Debug** para ver a discriminação por modelo e execução. Em **Details**, cada execução mostra seu próprio consumo, configuração, tentativas e linhagem.                                                                                                                               |
| Quem enviou a mensagem?                | Selecione o nome do remetente para consultar ou copiar o e-mail ou o ID da conta. As mensagens mostram o horário original de envio e o perfil atual do remetente. Suas mensagens têm o rótulo **You** e as de contas de serviço, **Service account**.                                                                              |

As métricas incluem tokens de entrada, tokens de entrada em cache, taxa de acertos do cache, tokens de saída, tempo até o primeiro token (TTFT), velocidade de geração e custo. Os tokens de entrada em cache já fazem parte do total de entrada. Expanda uma chamada ao modelo para ver os tempos daquela chamada. Cada resposta também identifica o modelo usado e a quantidade de ajustes na configuração. Mensagens na fila, orientações e histórico herdado de ramificações mantêm seus remetentes originais.

A seguir, use o [Agent Composer](agent-composer.md) para refinar o agente, [conecte sua aplicação](connect-application.md) a ele ou leia [Conceitos básicos](core-concepts.md) para entender como as conversas são organizadas.
