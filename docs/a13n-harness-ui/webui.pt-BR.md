---
title: Use a WebUI
description: Colabore com agentes no navegador usando conversas, o explorador de arquivos, a visualização de diffs do Git, terminais integrados e workers do coordenador.
---

A WebUI é a bancada para navegador do Harness UI. Ela compartilha o aplicativo e as conversas salvas com a TUI e acrescenta projetos, revisão de arquivos e diffs, terminais integrados, controle do navegador do host e colaboração.

| Quero…                                                      | Comece aqui                                                                                                                     |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| Receber uma primeira resposta                               | [Inicie o servidor](#start-the-server)                                                                                          |
| Trocar de agente, modelo ou diretório de trabalho           | [Configurações de agente e modelo](#agent-and-model-settings)                                                                   |
| Orientar o trabalho em andamento ou responder a uma decisão | [Orientação](#tool-executions-and-immediate-steering) e [Decisões pendentes](#pending-questions-approvals-and-external-results) |
| Revisar um arquivo ou diff com o agente                     | [Arquivos e alterações](#read-and-capture-host-files-and-git-changes)                                                           |
| Pedir ao agente que navegue ou anotar uma página            | [Navegador do host](host-browser.md#browse-on-the-host)                                                                         |
| Convidar colaboradores ou coordenar workers                 | [Compartilhamento](#share-a-thread-or-project) e [Coordenador](#work-with-a-coordinator)                                        |
| Rodar a WebUI remotamente ou atrás de um proxy              | [Opere e reinicie a WebUI](running-webui.md)                                                                                    |

## Inicie o servidor

Instale o Harness UI conforme o [Guia de instalação](installation.md) e execute:

```bash
a13n-harness-ui webui
```

1. Aguarde **WebUI ready** (endereço padrão `http://127.0.0.1:8765`) e abra o link de login exibido.
2. Na primeira execução, conecte um modelo no assistente de configuração, escolha **Controle total** ou **Sandbox** e clique em **Salvar e começar a conversar**.
3. Envie uma mensagem curta de teste e confirme que o modelo responde.

Para trocar a porta ou desativar painéis nativos do host (**Arquivos**, **Alterações**, **Terminal**, **Navegador**):

```bash
a13n-harness-ui webui --host 127.0.0.1 --port 9000
a13n-harness-ui webui --no-share-computer
```

```mermaid
flowchart TB
    Browser -->|Arquivos, alterações, terminal| Host[Conta do servidor WebUI]
    Browser -->|Envia mensagem| App[HarnessUiApp]
    App --> Agent[Execução do agente]
    Agent --> Environment[Ambiente ou dispositivo selecionado]

    class Browser app
    class App,Agent a13n
```

A chave de login da instância concede acesso completo à bancada e ao host. Para convidados, gere um [Link de compartilhamento](#share-a-thread-or-project). Para identidades gerenciadas e RBAC, use o [Service](../a13n-service/index.md).

## Organize projetos e trabalhe em uma conversa

Use o menu da barra lateral para alternar entre **Projetos**, agrupados por diretório, e **Conversas**, que exibe a lista de **Recentes** de todos os projetos.

1. Clique em **Adicionar projeto**, dê um nome a ele e vincule um ou mais diretórios do servidor.
2. Clique em **Início** ou no botão **+** do projeto para iniciar uma conversa. Também é possível conversar sem projeto.
3. Confira **Configurações de agente e modelo**, escreva sua mensagem e pressione **Enviar**.

### Ações comuns de conversa

Clique com o botão direito em uma conversa na barra lateral ou abra o menu de três pontos para acessar as mesmas ações. Na lista de conversas arquivadas, as conversas elegíveis oferecem Restaurar e Excluir.

| Ação                                     | Como fazer                                                                                                                                                                                                                                                           |
| ---------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Enviar ou quebrar linha                  | Por padrão, `Enter` envia e `Shift+Enter` insere uma nova linha.                                                                                                                                                                                                     |
| Anexar arquivos                          | Anexe, cole ou solte arquivos no campo de mensagem.                                                                                                                                                                                                                  |
| Buscar conversas                         | Clique em **Buscar** ou pressione `Cmd/Ctrl+F`.                                                                                                                                                                                                                      |
| Renomear, favoritar, arquivar ou excluir | Abra o menu **…** da conversa. **Excluir conversa** é permanente; primeiro, pare o trabalho ativo.                                                                                                                                                                   |
| Criar uma cópia ou ramificação           | Use **… → Duplicar conversa** ou passe o ponteiro sobre uma resposta e selecione **Ramificar em nova conversa**.                                                                                                                                                     |
| Editar mensagem enviada                  | Passe o ponteiro sobre a mensagem e escolha **Editar mensagem**. Selecione o ícone de confirmação para reenviá-la na mesma conversa.                                                                                                                                 |
| Navegar pelo histórico                   | Use a barra à esquerda para ir a uma das 12 entradas mais recentes. Abra **Histórico de entradas** para ver primeiro as mais novas. Selecione **Carregar entradas anteriores** para voltar mais longe. Em telas estreitas, role a conversa para revelar o histórico. |
| Consultar uso e custo                    | Abra o relatório de uso da conversa para ver totais de tokens e custo estimado em USD por modelo.                                                                                                                                                                    |

Editar substitui a mensagem escolhida e tudo o que vem depois. Durante a edição, você pode manter ou remover os anexos existentes. Se houver uma execução ativa, **Parar e enviar** a encerra antes de enviar a mensagem substituta. Pressione `Escape` para cancelar a edição sem interromper a execução.

Para exigir `Ctrl+Enter` (`⌘+Enter` em dispositivos Apple), abra **Configurações → Conversas → Entrada de mensagens**, altere **Enviar mensagens com** e salve. A opção fica em `webui.send_shortcut` na configuração da instância e vale em todos os navegadores. Nesse modo, `Enter` e `Shift+Enter` inserem uma nova linha. Em dispositivos com toque como entrada principal, Enter no teclado da tela insere uma linha nos dois modos.

Para sugerir ao agente que resuma históricos longos antes de iniciar uma tarefa, abra **Configurações → Conversas → Contexto e sugestões** e ative **Sugerir resumo antes de uma nova tarefa**. O **Limiar de resumo para nova tarefa (%)** tem como padrão 50% da janela de contexto do modelo. Se necessário, altere o valor e salve. O lembrete pode aparecer quando uma conversa nativa ou um worker ocioso de um coordenador inicia uma execução, ou quando uma retomada vinculada dá uma nova tarefa a um subagente existente. A orientação de uma execução ativa não aciona o lembrete.

Essa opção da instância vem desativada. No YAML, defina `webui.new_run_summary_reminder` como `{ enabled: true, threshold: 0.75 }` para ativar com limiar de 75%. Você também pode [Substituir o limiar por agente](extensions-and-mcp.md#context-management).

Para personalizar os atalhos da bancada, abra **Configurações → Conversas → Atalhos de teclado**, escolha uma combinação para cada ação e salve. Por padrão, `Ctrl+F` (`⌘F` em dispositivos Apple) abre a busca de conversas. No terminal, use `` Ctrl+` `` para abrir ou fechar e `` Ctrl+Shift+` `` para criar uma sessão. As demais ações começam sem atalho. **Desativado** desliga um atalho e mantém o controle visível. A bancada do proprietário carrega essas escolhas de `webui.shortcuts`, na configuração da instância. Ao editar o YAML diretamente, coloque `"off"` entre aspas.

O comando de nova conversa oferece `Ctrl+Shift+O` (`⌘⇧O`) para abas de navegador. Se você estiver em uma conversa de projeto, o atalho abre uma nova conversa com o mesmo projeto selecionado. Navegadores costumam reservar `Ctrl+N` (`⌘N`) para nova janela. Use essa combinação numa janela do aplicativo instalado ou num shell de desktop. O mesmo vale para `⌘,` no macOS, que navegadores usam para seus próprios ajustes. Editores mantêm a busca local, e o navegador do host e o terminal mantêm seus próprios controles de teclado.

Mensagens e prévias de Markdown renderizam fórmulas LaTeX (`$inline$` e `$$display$$`). Rascunhos compartilhados sobrevivem ao recarregamento da página e mostram um lápis na barra lateral até serem enviados ou limpos.

## Configurações de agente e modelo

Clique no modelo atual, no rodapé do campo de mensagem, para escolher **Agente**, **Modelo** e controles disponíveis, como **Raciocínio** e **Rápido**. As escolhas ficam salvas na conversa e valem na próxima execução. Para seguir o modelo do agente, use **Padrão do agente**. Para herdar uma opção do modelo, use **Padrão** no controle correspondente. Trocar de agente ou modelo redefine as opções salvas.

Abra **Opções da conversa → Ambientes** para escolher o modo de execução local e os diretórios de trabalho. **Seguir projeto** acompanha os diretórios do projeto; workers gerenciados podem escolher **Seguir coordenador**. Use **Personalizado** para editar uma cópia específica da conversa e clique em **Salvar**. **Detalhes da conversa → Configuração** exibe as mesmas opções. Você pode alterá-las durante uma execução, que mantém as configurações originais. Opções do cliente ACP, como o modelo, permanecem editáveis quando a conversa está ociosa.

## Execuções de ferramentas e orientação imediata

- **Orientar:** envie instruções com o agente em execução. Por padrão (`input.steering_mode: immediate`), a orientação interrompe a geração do modelo ou libera as esperas de ferramentas que oferecem suporte. Use `queued` na [Configuração](configuration.md#built-in-tools-and-subagents) para aguardar o próximo ponto seguro.
- **Trabalho em segundo plano:** abra **Trabalho em segundo plano → Ver tudo** para consultar ou cancelar execuções de ferramentas ativas retidas.
- **Parar:** cancela a execução ativa e impede que conclusões reativem o agente automaticamente até sua próxima mensagem.

## Perguntas, aprovações e resultados externos pendentes

Quando o agente faz uma pergunta assíncrona, aparece um cartão acima do campo de mensagem. Selecione opções ou digite uma resposta própria e clique em **Enviar resposta**. Você pode continuar a conversa, navegar entre perguntas, recolher o cartão sem perder o rascunho ou usar **Dispensar** para fechá-lo sem reativar o agente. Perguntas assíncronas sobrevivem à reinicialização e só ficam visíveis ao proprietário.

Em **Configurações → Conversas**, escolha **Síncrono (bloqueante)** para pausar a execução a cada pergunta.

Responda a decisões pendentes e solicitações ACP ou MCP nos cartões que ficam no fim da conversa. Se estiver lendo mensagens antigas, clique em **Resposta necessária** para voltar ao fim e revisar a solicitação. Envie sua resposta no próprio cartão.

| Solicitação             | Como responder                                                                   |
| ----------------------- | -------------------------------------------------------------------------------- |
| Pergunta                | Selecione uma opção ou digite texto livre.                                       |
| Aprovação de ferramenta | Confira o comando ou os argumentos e clique em **Aprovar uma vez** ou **Negar**. |
| Resultado externo       | Digite o resultado JSON em **Fornecer um resultado**.                            |
| Várias solicitações     | Preencha todos os itens do lote e clique em **Enviar respostas**.                |

### Limite de tempo de perguntas e aprovações

Cada lote de decisões bloqueantes compartilha uma contagem regressiva no servidor (`tools.interaction_timeout_seconds`, 120 segundos por padrão). Quando o tempo acaba, as aprovações são negadas e as perguntas sem resposta orientam o agente a prosseguir com suposições razoáveis.

## Leia arquivos do host e capture alterações do Git

Com um projeto vinculado e o compartilhamento do computador ativado:

- **Arquivos:** navegue por diretórios, visualize Markdown, busque (`Cmd/Ctrl+F`), renomeie, envie ou exclua arquivos. Para anexar um recorte, selecione linhas e clique em **Adicionar à conversa**.
- **Alterações:** examine diffs do Git e anexe blocos selecionados diretamente ao campo de mensagem.
- **Terminal:** abra um terminal nativo compartilhado que roda com a conta do servidor.
- **Navegador do host:** deixe o agente navegar ou anote capturas de tela com ele. Veja [Navegador do host](host-browser.md#browse-on-the-host).
- **MCP Apps interativos:** os [MCP Apps](mcp-apps.md) ativados aparecem junto aos resultados das ferramentas. Clique em **Abrir App** e **Ativar interações** para usá-los.

### Trabalhe em um worktree Git separado

Em um projeto Git com **Controle total** e compartilhamento do computador ativado, abra **Opções da conversa** no campo de mensagem, ative **Worktree** e envie a tarefa. O agente segue as convenções do projeto para criar e registrar um worktree Git isolado. Numa conversa existente, também é possível pedir que ele vincule um worktree, um pull request, uma issue ou outra URL HTTP(S).

Abra **Atividade** no cabeçalho da conversa. Quando houver referências, o cabeçalho mostra ícones compactos para worktrees e links. Ali você pode ver **Worktrees** e **Links**, junto de **Tarefas** e **Notas**, ou clicar em **Ver tudo** para abrir uma aba auxiliar dedicada. Use **Alterações**, **Arquivos** ou **Terminal** para abrir o worktree no caminho registrado. **Desvincular** remove a referência e deixa os arquivos no disco. Links acompanham cópias e ramificações de conversas. Convidados com acesso restrito não veem links ou worktrees.

## Entrada por voz

1. Abra **Configurações → Conversas → Ditado**, escolha **Assinatura Codex** ou um modelo com entrada de áudio e ative **Entrada por voz**.
2. Clique no microfone no campo de mensagem ou em um comentário de **Adicionar à conversa**, fale e clique em **Parar**.
3. A transcrição final entra na posição do cursor sem envio automático. A captura pelo microfone exige `localhost` ou HTTPS.

Com uma **assinatura Codex**, o texto das gravações mais longas aparece enquanto você fala. Se um trecho do áudio falhar, selecione **Tentar novamente**. Após parar a gravação, selecione **Usar original** para inserir a transcrição sem esperar pela revisão. Quando os controles de ditado estão em foco, **Enter** encerra a gravação e **Esc** cancela o ditado.

## Leia sua caixa de entrada

A **Caixa de entrada** reúne entregas solicitadas, marcos importantes e avisos de decisão de várias conversas. Para um item em **Precisa de você**, abra a conversa de origem e responda à pergunta estruturada ou envie uma mensagem lá.

1. Abra **Caixa de entrada** abaixo da busca de conversas. Os itens de **Precisa de você** aparecem antes de **Atualizações**.
2. Clique no item para ler ali mesmo, em **Abrir na conversa** para ir ao turno de origem ou em **Marcar como concluído** para removê-lo da lista de abertos.
3. Use os dois ícones ao lado de **Precisa de você** ou **Atualizações**. **Marcar todos como lidos** limpa os avisos de não lido e mantém os itens em **Abertos**. **Marcar todos como concluídos** move a seção inteira para **Concluídos**. As duas ações incluem itens de páginas ainda não carregadas.
4. Na conversa, use o envelope e a marca de confirmação no cartão **Enviado à caixa de entrada** para alterar o estado de leitura ou de conclusão sem sair da conversa. Em um cartão concluído, use **Voltar para Abertos** para reabri-lo.

Por padrão, ver a saída salva mais recente numa conversa em foco, enviar uma mensagem ou responder a uma decisão marca como lidos os itens anteriores da caixa de entrada. Desative **Configurações → Conversas → Caixa de entrada → Marcar itens da caixa de entrada como lidos automaticamente nas conversas** (`inbox.auto_mark_read: false`) para impedir essa marcação automática. Abrir um item diretamente ainda o marca como lido. O controle separado **Permitir que agentes publiquem na caixa de entrada** vale para novas execuções (`inbox.enabled`).

## Compartilhe uma thread ou projeto

1. Clique em **Compartilhar** na thread ou no menu do projeto e escolha o escopo **Thread** ou **Projeto**.
2. Selecione **Somente visualização** ou **Enviar mensagens** e escolha a validade do link: **1 hora**, **1 dia** (padrão), **7 dias** ou **Nunca expira**. Um link sem prazo de validade funciona enquanto a thread ou o projeto compartilhado estiver disponível e o link não for revogado.
3. Clique em **Criar link** e **Copiar link**. O segredo aparece uma única vez. Para gerenciar ou revogar links, use **Gerenciar links**.

Se vários processos da WebUI compartilharem um diretório de dados, atualize e reinicie todos os que atendem às solicitações de compartilhamento antes de criar o primeiro link com **Nunca expira**. Versões anteriores não conseguem listar nem abrir esses links. Durante a atualização, os links existentes e os novos com prazo de validade continuam funcionando.

> [!IMPORTANT]
> Compartilhe links de **Enviar mensagens** apenas com pessoas de confiança. As mensagens delas rodam com as ferramentas do agente e as permissões do ambiente configurado. Convidados não podem alterar configurações, aprovar ferramentas nem usar os painéis nativos de arquivos e terminal.

## Trabalhe com um coordenador

Um coordenador planeja o trabalho, delega a conversas independentes de workers e revisa os resultados. Workers enviam bloqueios ao coordenador. Se a próxima ação estiver fora do escopo combinado, o coordenador pede que você aprove, reduza o escopo ou interrompa a ação.

1. Selecione um projeto, ative **Coordenar agentes** em **Opções da conversa** e envie seu objetivo. Também é possível converter uma conversa ociosa de projeto com **Transformar em coordenador**.
2. Expanda o coordenador na barra lateral para consultar seus workers ou clique em **Novo worker** para atribuir uma tarefa diretamente.
3. Use **Pausar ou ativar acompanhamento automático** no menu do coordenador para decidir se a conclusão dos workers deve reativá-lo automaticamente.

Para pré-selecionar **Coordenar agentes** em novas conversas de projeto, ative **Configurações → Conversas → Novas conversas → Coordenar agentes por padrão** e salve. A opção de instância é `webui.coordinator_by_default`, desativada por padrão. Você ainda pode desmarcar **Coordenar agentes** antes da primeira mensagem.

## Colaboração entre agentes

Threads principais independentes, incluindo coordenadores, Bot e Live, podem encontrar e consultar threads principais visíveis em diferentes projetos. Workers gerenciados veem apenas a própria conversa e a do seu coordenador; só podem enviar mensagens ao coordenador responsável.

| Ferramenta                   | Cria ou aciona                                                                                                                       | Quem pode chamar                                                               |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------ |
| `list_threads`, `get_thread` | Encontrar conversas visíveis ou consultar seu histórico e a execução ativa                                                           | Threads principais independentes e workers, no escopo descrito acima           |
| `create_thread`              | Criar uma conversa independente em qualquer projeto ou sem projeto; use `coordinator=true` para criar um coordenador em um projeto   | Threads principais independentes                                               |
| `create_worker`              | Conversa de worker gerenciado no projeto do coordenador                                                                              | Somente coordenadores                                                          |
| `spawn_subagent`             | Execução subordinada na conversa atual                                                                                               | Conversas principais com subagentes dinâmicos ativados                         |
| `send_thread_message`        | Enviar uma mensagem de acompanhamento ou orientar uma execução ativa                                                                 | Threads principais independentes; workers só podem escrever ao seu coordenador |
| `stop_thread`                | Solicitar a interrupção da execução ativa de outra conversa com o recibo obtido em `get_thread`; para Live, usar os controles de voz | Threads principais independentes                                               |

Peça a um coordenador para abrir uma conversa separada sobre o planejamento da versão no projeto de QA. Ele enviará o link. Para delegar trabalho e receber relatórios por meio do coordenador, peça um worker. Se a criação por agentes estiver desativada, abra a conversa com o botão **+** ao lado do projeto.

Abra **Configurações → Agentes** para ajustar a política de criação:

- **Novas conversas e workers:** permita todos os agentes configurados, selecione agentes específicos ou desative a criação iniciada pelo agente. A criação manual continua disponível.
- **Subagentes:** ative a criação dinâmica, selecione funções integradas e defina o limite de concorrência.
- **Modelos permitidos:** adicione modelos para delegação a subagentes e para substituir o modelo de conversas ou workers. Subagentes sempre podem usar **Modelo da conversa atual**. Clique na estrela desse item para remover um padrão fixo.

Use **Quando usar** no editor de modelo ou agente para descrever tarefas adequadas. Também é possível editar a descrição pela linha de política selecionada.

## Consulte a memória e configure a bancada

- **Memória:** abra **Memória** na navegação inferior esquerda para consultar arquivos de memória global ou de projeto e execuções de organização automática. Gerencie as opções em **Configurações → Memória**.
- **Configurações:** use **Configurações** para ajustar **Agentes**, **Modelos**, **Contas e chaves de API**, **Conexões** (MCP e plugins), **Ambientes**, **Geral** (Live, notificações, diagnóstico) e os **Arquivos de configuração** diretamente. Veja as [Receitas de configuração](configuration-recipes.md) para configurar por arquivos.
- **Notificações e PWA:** ative avisos de navegador e tarefas em **Configurações → Preferências → Notificações**. Escolha **Workspace inteiro** ou **Somente minhas execuções** para avisos no aplicativo e em segundo plano. Minhas execuções inclui trabalho iniciado em qualquer aba deste perfil de navegador. Outros dispositivos têm configurações próprias. Você também pode instalar a WebUI como aplicativo para desktop ou celular pelo menu de instalação do navegador.
- **Operação remota:** veja [Opere e reinicie a WebUI](running-webui.md) para configurar chaves de autenticação, proxies reversos, reinicializações e logs do servidor.
