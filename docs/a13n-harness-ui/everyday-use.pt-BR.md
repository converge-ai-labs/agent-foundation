---
title: Use a TUI
description: Explore repositórios, oriente o agente, anexe arquivos, aprove ferramentas e retome trabalhos salvos na TUI do Harness UI.
---

Depois de concluir a [configuração](setup.md), abra a interface de terminal (TUI) do Harness UI no diretório do repositório:

```bash
a13n-harness-ui
```

Use `/status` para conferir o agente, o modelo e o workspace ativos. Digite uma tarefa e pressione **Ctrl+O** para mostrar ou ocultar os argumentos completos das ferramentas, as saídas das execuções e os diffs.

## Campo de mensagem, atalhos e controles

A ação de **Enter** depende do estado da execução:

| Estado                 | Ação de Enter                                         | Atalhos do campo de mensagem e da tela                                                                                                                                 |
| :--------------------- | :---------------------------------------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Em espera**          | Envia o rascunho como novo turno                      | **Ctrl+J** / **Alt+Enter**: nova linha; **Ctrl+G**: edita o rascunho em `$VISUAL`/`$EDITOR`; **Tab**: autocompleta; `$`: abre o seletor de Skills                      |
| **Agente trabalhando** | Envia uma orientação à execução ativa                 | **Ctrl+O**: mostra ou oculta detalhes de ferramentas; **F2**: alterna o painel de tarefas; **Ctrl+C**: cancela a execução; **Ctrl+End**: vai para a saída mais recente |
| **Decisão pendente**   | Confirma a escolha no cartão de aprovação ou pergunta | **Ctrl+T** / `/history`: mostra o histórico completo; **Alt+E**: inspeciona texto colado que foi recolhido (`> 1,000` caracteres); **Ctrl+D** / `/exit`: sai           |

Troque de modelo, ajuste o nível de raciocínio ou inspecione a execução sem sair da TUI. A [Referência de comandos](command-reference.md) traz a lista completa:

| Tarefa                         | Comando                                                                      |
| :----------------------------- | :--------------------------------------------------------------------------- |
| **Trocar de agente ou modelo** | `/agent <agent-id>`, `/model <model-id>`, `/model default`                   |
| **Raciocínio e velocidade**    | `/thinking`, `/pro on\|off\|reset`, `/fast on\|off\|reset`                   |
| **Inspecionar a execução**     | `/status`, `/environment`, `/subagents`, `/ps`, `/notes`, `/usage [details]` |
| **Aparência e rascunhos**      | `/theme auto\|dark\|light`, `/mouse on\|off`, `/recover`                     |

## Aprovações e perguntas

Em uma conversa salva, `/model`, `/thinking`, `/fast` e `/pro` guardam a escolha para as próximas execuções. Use `/model default` para voltar a usar o modelo do agente. Ao iniciar uma nova conversa, o Harness UI usa o modelo lembrado pelo projeto.

As perguntas assíncronas aparecem no aviso do campo de mensagem enquanto o agente continua trabalhando. Pressione **F3**, **Alt+Q** ou digite `/questions` para abrir o cartão. Se houver várias solicitações abertas, escolha uma na lista.

- Use as **setas para cima e para baixo** para escolher uma opção, **Espaço** para marcar ou desmarcar opções de seleção múltipla ou **Tab** para digitar uma resposta própria. **Enter** confirma e avança. Ao confirmar a última resposta, ela é enviada mesmo que haja uma execução em andamento.
- Na lista de opções, use as **setas para a esquerda e para a direita** para navegar entre perguntas ou **Ctrl+P/Ctrl+N** para trocar de solicitação. **Esc** volta do editor à lista de opções e, se pressionado novamente, recolhe o cartão. **Ctrl+C** também recolhe o cartão. O rascunho da conversa e as respostas incompletas ficam salvos.
- Pressione **Ctrl+X** para dispensar a solicitação sem reativar o agente. Em scripts, use `/questions list` para consultar as solicitações abertas e copiar um comando de resposta.

No modo `sync`, as aprovações de ferramentas e as perguntas pausam a execução e abrem um cartão de decisão:

- **Aprovação de ferramentas:** confira o nome, os argumentos e o resumo do risco. Em seguida, selecione **Aprovar uma vez**, **Negar** ou **Negar com justificativa**. Na última opção, você pode orientar o modelo a ajustar o plano.
- **Perguntas estruturadas:** navegue com as **setas para cima e para baixo** (use **Espaço** para seleção múltipla) e pressione **Enter**. Para responder com texto livre, pressione **Tab**.

Ajuste os controles de interação no YAML principal ou no YAML do projeto e confira o resultado com `a13n-harness-ui config validate`:

```yaml
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  interaction_timeout_seconds: 120
  enable_codeact: true
```

## Anexos, threads salvas, objetivos e shell do host

- **Anexar arquivos e capturas de tela:** execute `/attach "path/to/file"` ou cole imagens da área de transferência com **Ctrl+V** ou `/paste-image`. Os arquivos de trabalho da thread ficam em `attachments/` (preservado entre turnos), `tmp/` (reutilizado entre turnos) e `tmp/tool-results/` (limpo ao fim da execução).
- **Retomar conversas:** execute `/resume` para navegar pelas threads. Use as **setas para cima e para baixo** ou **PageUp/PageDown** para navegar, **Ctrl+A** para listar todos os projetos, **F2** para renomear e **Enter** para carregar.
- **Definir objetivos autônomos com vários turnos:** comece com `/goal` para o agente trabalhar em etapas, verificar o resultado e conferir os critérios de conclusão entre turnos:
  ```text
  /goal Refactor the database connection pool, run the test suite, and resolve any regressions.
  ```
- **Executar comandos no shell do host:** anteponha `!` a comandos como `!git status` ou `!pytest -q` para executá-los imediatamente no shell local, sem consumir tokens do modelo.
