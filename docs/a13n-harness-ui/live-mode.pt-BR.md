---
title: Modo Live
description: Configure conversas por voz na WebUI com uma assinatura Codex, coordene tarefas pela thread Live e receba resultados falados enquanto o trabalho continua.
---

O **modo Live** permite conversar com um agente por áudio WebRTC bidirecional enquanto você navega na WebUI. O Codex Live cuida da conversa, e uma thread Live persistente executa tarefas delegadas ou coordena trabalhos em outras threads. Encerrar a chamada mantém as tarefas em andamento. Consulte o resultado de cada tarefa na thread que a executou.

## Ative o modo Live

Configure um [Modelo nativo com assinatura Codex](models-and-authentication.md#codex-model-example) e entre em uma conta com acesso ao Codex Live. Em um navegador com suporte a microfone, abra a WebUI por HTTPS ou `localhost`.

1. Abra **Configurações → Conversas → Voz Live** (`/settings/chats#live`) e ative **Live**.
2. Expanda **Configurações de voz** e escolha um **Modelo Codex** cadastrado. O modo Live exige `authentication.kind: codex_subscription`.
3. Escolha uma voz compatível, como `cove` ou `juniper`. Use **Arquivos do workspace** para definir se o executor Live pode ler e editar arquivos no workspace dele.
4. Salve as configurações e clique em **Abrir Live**, ou abra **Live** pelo menu do workspace.
5. Clique em **Iniciar voz** e permita o acesso ao microfone. Quando aparecer **Conectado**, fale normalmente. Você pode interromper a resposta falada.
6. Faça um pedido curto, como *“Crie uma tarefa para revisar as alterações mais recentes no meu projeto.”* Confira as legendas e ouça a resposta.
7. Clique em **Parar** no cabeçalho do workspace ou em **Parar voz** na página Live para encerrar a chamada.

Você também pode configurar o modo Live no `a13n-harness-ui.yaml` principal:

```yaml title="a13n-harness-ui.yaml"
live:
  enabled: true
  model: model-codex
  voice: cove
  files_enabled: true
  instructions: "Keep spoken answers concise and natural."
```

Substitua `model-codex` pelo ID do seu modelo com assinatura Codex e execute `a13n-harness-ui config validate`. O modelo selecionado roda o executor Live e fornece o grupo de contas de assinatura para voz. A fala usa a configuração predefinida do runtime do Codex Live. Depois de salvar as configurações ou abrir a página Live, o microfone fica desligado até você clicar em **Iniciar voz**.

## Converse enquanto trabalha

Pedidos que exigem ferramentas, arquivos, conhecimento sobre o projeto ou coordenação são delegados à thread Live. Se estiver ociosa, ela inicia uma execução. Se houver uma execução ativa compatível, a thread repassa as novas instruções à execução.

1. Descreva a tarefa e informe o projeto ou a thread de destino quando o trabalho fizer parte de um projeto existente.
2. O executor Live usa notas, tarefas, colaboração entre threads, acesso opcional a arquivos do workspace e memória global em arquivos quando ativada. O workspace dele é `<configuration-directory>/live-workspace`. Ele não herda projeto, shell, servidores MCP, plugins, Skills, CodeAct nem a lista de subagentes do agente padrão. Tarefas que precisam de mais recursos passam por threads principais ou coordenadores que têm as ferramentas necessárias.
3. Clique em **Abrir tarefas e decisões** para abrir a thread Live, acompanhar a coordenação e responder às decisões pendentes. Abra a thread de uma tarefa delegada para ver os detalhes da execução e os resultados.
4. Continue navegando na mesma aba da WebUI durante a conversa. O indicador **Microfone ligado** e o botão **Parar** continuam disponíveis no cabeçalho.
5. Encerre a chamada quando quiser. Para parar a execução de uma tarefa, cancele-a separadamente na thread dela.

Cada processo do aplicativo permite que um navegador controle a chamada. Recarregar a página, sair da WebUI ou perder a conexão encerra a chamada. Clique em **Iniciar voz** para reconectar. Se você mudar as configurações do modo Live durante uma chamada, reinicie a voz antes de enviar outra tarefa.

## Resultados e relatórios

Quando o executor Live salva um resultado bem-sucedido, o texto final é enviado ao Codex Live para uma resposta falada. Se houver uma decisão pendente, a resposta indica a thread Live. Saídas parciais, raciocínio privado e atividade de ferramentas não são narrados automaticamente.

Outras threads principais e coordenadores podem enviar atualizações a uma chamada ativa com a ferramenta de mensagens entre threads:

```python
send_thread_message(
    thread_id="live",
    message="The requested unit tests passed. Review the results in this Thread.",
    kind="report",
)
```

- `kind="report"` envia ao modelo de voz um texto com atribuição de origem, para contextualizar uma atualização falada.
- `kind="task"` envia trabalho ao executor Live, sujeito ao estado da execução e às decisões pendentes.
- Workers gerenciados e threads subordinadas enviam resultados pela thread responsável ou pelo coordenador. Eles não enviam mensagens diretamente à voz Live.
- Sem uma chamada ativa, a mensagem é ignorada com `live_offline`. Reconectar não reenvia a mensagem; os resultados continuam na thread de origem.

A transcrição final da fala é salva separadamente do histórico de tarefas. Uma nova chamada pode usar transcrições recentes como contexto. Consulte a thread de origem para ver o resultado completo da tarefa.

## Privacidade e erros de conexão

O áudio trafega diretamente entre o navegador e a OpenAI por WebRTC criptografado. O Harness UI gerencia a conexão, as legendas e a delegação de tarefas. As credenciais da assinatura ficam no backend. A OpenAI processa a fala e o contexto de conversa fornecido. Arquivos lidos pelo executor podem entrar nas requisições ao modelo, e resultados enviados para respostas faladas entram no contexto da voz. Ajuste o acesso a arquivos e as permissões de tarefas conforme necessário.

| Problema comum                           | Como resolver                                                                                             |
| ---------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| **Botão Iniciar voz desativado**         | Ative o modo Live em **Configurações → Conversas → Voz Live** e escolha um modelo com assinatura Codex.   |
| **Permissão de microfone bloqueada**     | Permita o acesso ao microfone e use HTTPS ou `localhost`.                                                 |
| **Outro navegador controla o modo Live** | Encerre a chamada na aba que a controla antes de iniciá-la em outro navegador ou aba.                     |
| **Conexão com Codex rejeitada**          | Confira a conta de assinatura escolhida, seu acesso ao Codex Live e a conectividade com ChatGPT e OpenAI. |
| **Voz incompatível**                     | Selecione uma voz atual, como `cove`. Os valores antigos `marin` e `cedar` não iniciam chamadas.          |
| **Conexão caiu**                         | Confira o acesso à rede e inicie outra chamada manualmente.                                               |
| **A tarefa exige uma decisão**           | Clique em **Abrir tarefas e decisões** e resolva a pendência na thread Live.                              |
| **O áudio caiu durante uma tarefa**      | Confira a tarefa na thread dela. A execução continua mesmo se a chamada for encerrada ou cair.            |
