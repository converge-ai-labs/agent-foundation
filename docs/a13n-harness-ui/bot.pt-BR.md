---
title: Bot
description: Ative o Bot de operação contínua da WebUI para coordenar threads em vários projetos, executar listas de verificação periódicas e processar eventos de conectores.
---

O Bot fica na barra lateral da WebUI e atende a toda a instância. Dê a ele um objetivo contínuo. O Bot pode encontrar ou criar projetos, iniciar threads de trabalho comuns e examinar os resultados salvos em verificações posteriores. Sua conversa usa o mesmo leitor de threads, editor e painéis nativos das demais conversas.

## Ative e configure o Bot

1. Abra **Bot** na barra lateral. Ele vem desativado. A configuração inicial oferece seletores independentes de agente e modelo, ambos inicialmente em **Padrão**. O agente segue o padrão global; o modelo segue o agente selecionado.
2. Opcionalmente, adicione instruções personalizadas, como seu estilo de coordenação preferido. Elas complementam as instruções integradas. As orientações do `AGENTS.md` global capturadas na execução também se aplicam.
3. Selecione **Ativar Bot**. Na primeira ativação em que puder rodar, o servidor envia uma mensagem predefinida visível do usuário pedindo ao Bot para conhecer e explicar seu workspace. Essa mensagem faz uma requisição normal ao modelo e pode gerar custo. Você pode continuar a conversa imediatamente. A primeira verificação periódica é agendada para depois de um intervalo completo, mesmo que você não envie mensagem. Para editar depois, abra **Configurações → Bot**.

O intervalo padrão do Heartbeat é de **uma hora**. Abrir a página não chama o modelo. A apresentação do workspace roda uma vez, sem depender do Heartbeat nem de um navegador conectado. Histórico existente ou uma tentativa anterior impedem sua repetição ao reiniciar ou reativar o Bot. Uma tentativa malsucedida fica visível e pode ser examinada nas verificações seguintes. Mantenha o servidor WebUI rodando para processar o Heartbeat. O Bot é compartilhado por quem usa a chave da instância e fica indisponível para convidados com acesso restrito. O [Modo Live](live-mode.md) é independente.

Acrescente estes campos ao bloco `webui` existente no YAML principal selecionado:

```yaml title="a13n-harness-ui.yaml — Bot"
webui:
  bot:
    enabled: true
    agent: null # Follow a native defaults.agent; a native Agent ID selects its execution settings
    model: null # Follow the selected Agent's Model; an existing Model ID overrides it
    files_enabled: null # Follow the Agent; true/false overrides this axis for Bot
    shell_enabled: null
    computer_enabled: null
    instructions: "Prefer coordinating work in project Threads."
    heartbeat_enabled: true
    interval_seconds: 3600
    connector_interval_seconds: 60
```

O Bot herda do agente selecionado as capacidades (inclusive compactação e resumo de retomada), ferramentas e permissões, subagentes, plugins e seleções de servidores MCP. As instruções de função são substituídas pela política integrada do Bot e pelas instruções opcionais que você definiu. O acesso nativo a arquivos, shell e computador segue `dynamic_environment` no agente selecionado. Em `webui.bot`, cada campo correspondente (`files_enabled`, `shell_enabled`, `computer_enabled`) herda a opção com `null` ou quando omitido; defina `true` ou `false` para substituir o valor daquele recurso. Sem agente, os padrões nativos ativam os três. As listas de ferramentas permitidas, permissões e limites dos ambientes continuam valendo. O navegador usa o navegador do host existente, quando ativado. `ask_user_question` fica desativado; o Bot pede esclarecimentos na conversa normal.

O Bot usa agentes e modelos nativos. Se especificar `webui.bot.agent`, indique um agente nativo. Com `null` ou sem o campo, ele segue `defaults.agent` se esse agente for nativo. Um agente ACP padrão global continua disponível para threads comuns. Se o Bot não tiver agente selecionado, defina `webui.bot.model` para usar as configurações de execução integradas. Quando há um agente, `model` omitido ou `null` segue o modelo desse agente; um ID explícito tem prioridade. Trocar de agente preserva a escolha explícita do modelo. Referências inválidas a agente ou modelo fazem a atualização ser rejeitada, preservando a configuração aceita anteriormente. Sem um modelo efetivo, a execução não inicia. Mudanças valem para execuções futuras; cada execução já iniciada mantém a configuração capturada.

O intervalo do Heartbeat aceita de 60 a 86.400 segundos. O intervalo de entrega dos conectores aceita de 1 a 86.400 segundos. Instruções personalizadas aceitam até 1.048.576 caracteres. Valide as edições com `a13n-harness-ui config validate`.

## Coordene trabalho e memória

O Bot tem um workspace exclusivo, `bot/`, ao lado do YAML principal selecionado. Na configuração padrão, ele fica em `~/.a13n-harness-ui/bot/`. `--config` explícito muda o diretório pai. Esse continua sendo o diretório de trabalho padrão do Bot, mesmo depois de abrir um ambiente de projeto. O Bot resolve tarefas curtas e bem delimitadas com ferramentas nativas e delega implementações, pesquisas ou operações demoradas a threads de trabalho. Use `bot/` para listas de verificação e notas de coordenação e mantenha o código nos diretórios dos projetos.

O Bot pode acessar diretamente os ambientes de todos os projetos configurados, sem criar uma thread só para usar seus arquivos ou ferramentas:

1. Use `list_environment_targets` para descobrir os destinos capturados na execução atual.
2. Use `open_environment_target` com o ID do destino escolhido.
3. Use os caminhos virtuais retornados para operações de arquivos e aliases explícitos para shell ou Computer Use. O diretório padrão do Bot permanece o mesmo.

Cada destino de projeto usa suas raízes, seu perfil local, os vínculos com dispositivos e o ambiente padrão configurado. O agente, os servidores MCP e as extensões de execução do projeto não substituem a política do Bot. As conexões são abertas sob demanda. Se um destino estiver indisponível, outros trabalhos seguem normalmente. Cada destino mantém sua própria sessão, mesmo quando aponta para o mesmo diretório. Alterações na configuração afetam execuções futuras. O destino `host-desktop` oferece Computer Use no host quando ativado e disponível. O navegador pertence ao host e é independente dos destinos de projeto. Permissões de ferramentas e limites de ambientes continuam valendo; para ações com consequências, verifique a autorização específica.

Guarde as orientações permanentes do workspace em `bot/AGENTS.md`. Quando presente, o conteúdo é incluído em cada execução do Bot como contexto de arquivo de tamanho limitado, junto ao `AGENTS.md` global.

O Bot gerencia verificações recorrentes em `bot/HEARTBEAT.md`. A cada disparo do Heartbeat, o Bot recebe instruções para ler `bot/HEARTBEAT.md` sob demanda, caso exista, e seguir a lista de verificação. O Bot pode criar e editar o arquivo para acompanhar verificações, prioridades e critérios de acompanhamento, além de remover itens obsoletos. Você também pode editá-lo. Sem o arquivo, o Heartbeat continua funcionando. As alterações valem nos próximos disparos, conforme o agendamento configurado.

Para programar a execução de um prompt específico no Bot, abra **Agendamentos** na WebUI e selecione o Bot como destino. Você também pode pedir a um agente em uma conversa raiz interativa que crie o agendamento com `target="thread_bot"`. Peça a esse agente para listar os agendamentos correspondentes ou consultar o histórico de execuções. As execuções que têm o Bot como destino incluem um link para o chat do Bot, onde você pode ler a conversa.

Se uma ferramenta em segundo plano ou um subagente assíncrono terminar durante uma execução ativa do Bot, o host envia um aviso de estado a essa execução. Se o Bot estiver ocioso, o resultado fica retido para inspeção na próxima execução permitida.

O Bot pode chamar `create_project` para registrar a configuração de um projeto e `create_thread` para iniciar uma conversa de trabalho independente, seguindo a política compartilhada de seleção de modelos para criar agentes (**Configurações → Agentes**). O Bot acompanha separadamente a criação do projeto e da thread, a aceitação da execução e a conclusão da tarefa. Antes de informar que a tarefa terminou, confere o resultado salvo na thread.

Com a memória ativada, o Bot usa as ferramentas existentes para acessar a memória global e seu escopo `bot` em `memory/bot/`, ao lado do YAML principal. Ele mantém `MEMORY.md` como um mapa conciso do workspace e guarda em arquivos temáticos o conhecimento duradouro sobre os projetos, com referências e incertezas. Os disparos do Heartbeat verificam em lotes limitados projetos relevantes, alterados ou ainda desconhecidos. O Bot usa os mecanismos existentes, sem banco de perfis de projeto ou pipeline de extração de memória dedicado.

Com a memória ativada, o Bot localiza os IDs atuais dos projetos e chama `read_project_memory` conforme necessário para ler um contexto de referência limitado e somente leitura. Ele começa pelos índices e abre arquivos específicos quando precisa. Antes de criar trabalho para um projeto, confirma o projeto e passa seu ID explicitamente a `create_thread`. Use as notas do Bot para transferências de trabalho em andamento, e a memória global para preferências compartilhadas entre projetos. A apresentação inicial se limita a reconhecer o workspace e manter a memória.

## Notas do Bot

Os agentes mantêm uma nota curta de passagem de trabalho em Markdown por thread principal comum. Quando o Bot está ativo, threads de trabalho registram cedo as tarefas que continuarão, atualizam avanços e bloqueios relevantes e conferem a nota antes de encerrar o turno. Elas removem tarefas concluídas ou canceladas e apagam a nota quando não há nada a acompanhar. Cada thread usa `read_bot_note()`, `write_bot_note(content)` e `clear_bot_note()` para sua própria nota. A nota atual e o estado de ativação e pausa do Bot entram automaticamente no contexto do modelo. O Bot pode consultar as notas das threads principais comuns e listar resumos com limite de tamanho usando `list_bot_notes`.

Abra **Notas de trabalho** no painel auxiliar do Bot para ver links das threads, projetos, horário da última atualização e prévias em Markdown. Expanda uma nota para lê-la inteira. O painel de notas de uma thread comum também mostra sua nota do Bot, separada das anotações privadas de trabalho. As duas telas são somente leitura.

As notas registram objetivos, referências, descobertas e próximos passos, até 16 KiB em UTF-8. Um conteúdo vazio apaga a nota; um conteúdo idêntico não a altera. Vale a última gravação confirmada. Com o Bot desativado, os agentes deixam de receber as ferramentas de notas e o contexto de transferência. As notas salvas continuam disponíveis nas telas de leitura. Arquivar preserva a nota. Uma cópia da thread começa sem nota, e excluir a thread apaga seu espaço de nota. Gravar uma nota não ativa o Bot. Com o Bot ligado e as ferramentas disponíveis, uma thread que precisa comunicar uma transferência, um resultado, um bloqueio ou uma pergunta primeiro atualiza sua nota e depois envia uma mensagem com conteúdo relevante via `send_thread_message(thread_id='thread_bot', kind='report', message=...)`. O host preserva a identidade da thread de origem e notifica o ciclo de entrega existente do Bot. Relatórios aguardam enquanto o Bot estiver desligado, em pausa, indisponível ou esperando uma decisão humana. Workers gerenciados enviam seus relatórios pelo coordenador. As entradas que o Bot envia a outras threads incluem instruções ocultas de encaminhamento da resposta. Quem recebe a tarefa entrega o relatório e também preserva o resultado final salvo.

## Mensagens e decisões

O rodapé sempre mostra contexto e custo à direita. Os controles de inspeção de tarefas e execução ficam à esquerda no modo **Depuração**. Conversas comuns mantêm o rodapé habitual. O indicador de contexto mostra a capacidade do modelo capturado e a quantidade de tokens da última requisição principal. Sem metadados de capacidade, indica valor desconhecido. Avisos de conexão, erros com ação possível e aprovações ficam visíveis fora da depuração. Avisos genéricos de interrupção do host ficam disponíveis no diagnóstico do modo Depuração.

Use **Entrada por voz** quando o ditado estiver configurado. O Bot usa o mesmo gravador e as mesmas configurações de transcrição das conversas comuns, inclusive a seleção da conta de assinatura. Ao parar de gravar, a transcrição final é inserida uma vez no rascunho e aguarda envio manual. Anexos e entrada por voz ficam disponíveis mesmo com a depuração desligada e durante o trabalho do Bot.

A conversa do Bot mostra suas mensagens, textos intermediários do agente, respostas finais e mensagens proativas publicadas intencionalmente. Os registros de trabalho exibem raciocínio disponível, chamadas de ferramentas, resultados e progresso da execução nas mesmas seções recolhíveis das conversas normais, inclusive após recarregar. Instruções ocultas e conteúdo marcado com `display: false` permanecem ocultos. Ao receber uma mensagem humana, o Bot responde brevemente antes de trabalho demorado e compartilha avanços úteis. Cada trecho visível de texto do agente, ao terminar, marca o Bot como não lido e gera uma notificação de mensagem, inclusive texto intermediário antes de ferramentas. O encerramento da execução não repete a notificação. Enquanto `/bot` está aberto, os avisos do Bot dentro da WebUI ficam silenciosos; os de outras conversas continuam aparecendo. O estado de leitura e as regras de notificações push do sistema não mudam. Logs de trabalho, raciocínio e tokens transmitidos não geram notificações próprias.

Nos disparos do Heartbeat e em outros trabalhos automáticos, o Bot usa ferramentas sem introdução ou narração de rotina. Ele relata resultados importantes de forma concisa, bloqueios que exigem ação e decisões que precisam da sua atenção. Notas e tarefas guardam os detalhes internos da coordenação. Quando não precisa responder, o Bot chama a ferramenta de saída nativa `finish_silently` para encerrar com sucesso sem publicar mensagem. Textos já exibidos continuam visíveis. A chamada e seu resultado ficam ocultos nas conversas em tempo real e salvas, e o histórico de execução continua disponível para inspeção. O Bot pode publicar explicitamente um resultado verificado, um bloqueio ou uma pergunta.

Responda a decisões humanas pendentes diretamente na conversa do Bot. O Bot tem uma única tela de conversa: ações de notificações e links antigos de thread do Bot abrem essa tela. Heartbeats e eventos externos não respondem a aprovações. Quando disponíveis no servidor, Arquivos e Navegador aparecem no seletor de painéis nativo. O Bot usa a implementação existente do navegador.

O Bot usa o campo de mensagem compartilhado normal: participantes de confiança editam o mesmo texto e a mesma seleção de anexos, com presença, sincronização e retenção de rascunho no servidor. Abrir ou recarregar `/bot` restaura o rascunho compartilhado sem iniciar execução. As ações de envio e orientação aguardam a sincronização e só retiram do rascunho as edições capturadas após aceitação. Edições concorrentes e entradas rejeitadas permanecem no rascunho. Se a resposta ao envio for incerta, mantenha o comando retido e use a ação explícita de repetir. A nova tentativa reutiliza o ID, as partes ordenadas e a captura da mesma entrada. O Bot fica fora de compartilhamentos restritos a convidados. Quando ocioso, o Bot inicia uma execução nativa assim que recebe uma mensagem nova. Se estiver trabalhando, usa a orientação nativa imediata naquela execução exata, mesmo quando iniciada pelo Heartbeat ou por um conector. A resposta final em texto aparece na conversa. Uma execução em preparação, em cancelamento ou desatualizada pode rejeitar a orientação. O rascunho fica disponível para novo envio. A rejeição não enfileira a mensagem nem inicia outra execução. Acompanhe a conversa ou confira o resultado salvo na thread para confirmar a conclusão do trabalho aceito.

## Pause e recupere o Bot

Use o ícone de pausa para suspender o processamento automático. O Bot continua recebendo disparos do Heartbeat, eventos de conectores selecionados e relatórios explícitos de threads. Mensagens humanas diretas continuam funcionando. A pausa não cancela execuções nem redefine o relógio do Heartbeat. Para parar apenas os disparos e manter a entrega dos conectores, desative o Heartbeat separadamente.

Desative o Bot nas configurações para parar novos disparos e entregas. Histórico, configurações, notas e entradas pendentes são preservados. O trabalho já aceito e as outras threads continuam. A conversa fica somente leitura. Ao reativar o Bot nas configurações, uma oportunidade de entrega posterior pode processar as entradas retidas. Decisões humanas pendentes só podem ser retomadas após a reativação.

Uma execução que falhar preserva a entrada e o erro para inspeção, sem pausar a automação. Um disparo posterior do Heartbeat ou outra entrada automática inicia uma nova execução, que verifica a falha antes de continuar, sem repetir a entrada nem os efeitos de ferramentas. Uma execução bem-sucedida limpa o erro atual e preserva o histórico da entrada que falhou. A pausa explícita permanece. A automação pausa se houver entradas com admissão ou conclusão incerta, execuções canceladas manualmente ou entradas inacabadas encontradas após reiniciar o servidor. Entradas humanas de filas antigas são marcadas como interrompidas, para que você possa conferir efeitos incertos antes de enviar uma mensagem de acompanhamento. O Bot segue o ciclo de vida nativo, sem limite de tempo próprio para execuções. Ao atualizar a configuração, remova a chave obsoleta `webui.bot.run_timeout_seconds` se ela estiver presente. Intervalos perdidos do Heartbeat são agrupados em um único disparo.

## Recebimento de eventos de conectores

O host armazena no banco de dados privado as configurações, as credenciais e os envelopes de eventos selecionados dos conectores. O Heartbeat e os eventos de conectores selecionados usam a mesma caixa de entrada automática, sem depender de execução ativa no modelo. Periodicamente, uma tentativa de entrega reúne de forma equilibrada um disparo pendente e eventos de vários conectores e inicia ou orienta a operação exata do Bot. A aceitação pela execução nativa consome o lote imediatamente. Decisões humanas pendentes bloqueiam a entrega.

Gerencie contas em **Configurações → Conexões → Conectores** ou abra um cartão de configuração oferecido na conversa. [Conectores](connectors.md) oferece um SDK para plugins confiáveis, formulários estruturados de configuração e de regras, estado privado e registro atômico de eventos. O provedor integrado do GitHub expõe ferramentas do serviço usando a biblioteca reutilizável Remote MCP, sem acrescentar uma opção de configuração MCP genérica. Cada plugin que produz eventos controla a coleta e a avaliação das condições. As credenciais dos conectores ficam em texto puro no banco de dados local privado. Proteja o diretório de dados e os backups. Os dados de eventos externos fornecem contexto para as tarefas; chamadas de ferramentas sensíveis continuam sujeitas às permissões configuradas e às aprovações humanas.

Para integrar um cliente, consulte a [API HTTP do Bot](http-api.md#bot). Para editar o YAML principal, consulte a [Referência de configuração](configuration.md#webui-bot).
