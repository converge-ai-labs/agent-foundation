---
title: Automação e solução de problemas
description: Execute tarefas avulsas de agentes em CI ou scripts, consulte logs de diagnóstico, atualize a instalação e retome threads interrompidas.
---

Use `a13n-harness-ui run` para tarefas avulsas em scripts e jobs de CI, sem interface interativa. Antes de repetir uma operação interrompida, consulte o estado da execução e os checkpoints salvos.

## Automação e diagnóstico

Após concluir a [configuração](setup.md), execute as tarefas não interativas a partir do diretório do projeto de destino. Passe as opções globais antes do subcomando:

```console
# Print final text answer
a13n-harness-ui run "Review the current diff"

# Emit structured JSON operation receipt (exit 0 = completed, nonzero = failed/suspended)
a13n-harness-ui run "Review the current diff" --format json

# Continue a saved Thread or force Sandbox mode
a13n-harness-ui run "Summarize the next step" --resume thread-id --format json
a13n-harness-ui --environment-mode sandbox run "Inspect the repository"
```

Execuções avulsas sempre rodam sem supervisão. O agente não recebe ferramentas que exigem entrada externa ou aprovação estática. A revisão de shell e outras verificações que dependem dos argumentos continuam ativas: chamadas que exigem aprovação falham sem suspender a execução. `run --resume` mantém o projeto e os diretórios raiz salvos na thread. Se uma decisão pendente impedir o início da execução, responda em um terminal interativo com `a13n-harness-ui --resume thread-id`.

| Sintoma                                         | Solução                                                                                                                                               |
| ----------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| Uma alteração na configuração não surte efeito  | Execute `a13n-harness-ui config validate` e `config show`. Uma edição inválida mantém a configuração anterior em uso.                                 |
| O agente não inicia                             | Confira os IDs dos modelos, as chaves das capacidades, os IDs da lista de subagentes e nomes duplicados entre subagentes personalizados e integrados. |
| O Sandbox não fica pronto                       | Execute `a13n-harness-ui doctor` e resolva os pré-requisitos indicados.                                                                               |
| Envio recusado ou rascunho fechado              | Restaure o texto com `/recover`, corrija o problema indicado e reenvie.                                                                               |
| `[System] Retrying model request…`              | Houve uma interrupção temporária no provedor. São feitas até 5 tentativas por turno, sem repetir chamadas de ferramenta concluídas.                   |
| Erros de importação no checkout do código-fonte | Execute `make sync` (ou `make a13n-harness-ui`) após trocar de branch.                                                                                |

Para controlar uma sessão de um editor ou outro programa, use [ACP](agent-client-protocol.md).

Consulte [Rastreamento](observation.md) para configurar telemetria OTLP, [WebUI](webui.md) para retomar o trabalho após reiniciar o servidor e a [Referência de comandos](command-reference.md) para ver a sintaxe completa da CLI.

## Logs, atualizações e encerramento

### Relatórios de diagnóstico e recuperação por checkpoint

1. **Logs e relatórios de falha:** falhas inesperadas geram arquivos `a13n-harness-ui-error-*.json` no diretório temporário do sistema. Revise-os antes de compartilhar; nenhum dado é enviado automaticamente. Os logs interativos passam por rotação em `<data-root>/logs/terminal.log` (5 MiB, 3 backups, com correlação por ID de execução).
2. **Retomar após sair ou após uma falha:** reabra a thread com o comando exibido, `a13n-harness-ui --resume <thread-id>`, e consulte `/status` e `/history`. Os resultados de ferramentas já concluídas são preservados. Chamadas pendentes que admitem nova tentativa seguem [`tool_recovery="declared"`](../a13n-harness/state-and-resume.md#resume-unanswered-tool-calls) e passam por novas verificações de permissão.

### Atualize o Harness UI e o runtime do Envd

Feche as sessões ativas da TUI e da WebUI antes de atualizar uma instalação feita com `uv tool`:

```console
a13n-harness-ui update
```

Se o uv exibir `Failed to clone` ao atualizar um diretório de ferramentas em ZFS no Linux, use o modo de cópia. `a13n-harness-ui update` seleciona esse modo automaticamente, a menos que `UV_LINK_MODE` tenha um valor não vazio. Em scripts ou em versões antigas que ainda apresentam esse erro, chame o uv diretamente em modo de cópia:

```bash
UV_LINK_MODE=copy uv tool upgrade a13n-harness-ui
```

Na WebUI, abra **Configurações → Diagnóstico → Sobre** para conferir a versão instalada, as versões disponíveis e os avisos de segurança aplicáveis. No terminal, as versões disponíveis aparecem em um aviso do sistema. Atualize com o gerenciador de pacotes que instalou o Harness UI.

Para ignorar a verificação em uma única inicialização, passe `--no-update-check` antes do subcomando `webui` ou ao iniciar a TUI. Para desativá-la nas duas interfaces, adicione a configuração a seguir a `a13n-harness-ui.yaml`:

```yaml title="a13n-harness-ui.yaml"
process:
  update_check: false
```

Use `process.terminal_update_check: false` para desativar apenas o aviso do terminal.

Antes de conferir ou baixar o binário `a13n-envd` compatível com o modo Sandbox, ou de atualizar um daemon independente, encerre as instâncias em execução que usam o mesmo diretório de dados:

```console
a13n-harness-ui envd update --check
a13n-harness-ui envd update
a13n-harness-ui envd update --executable /absolute/path/to/a13n-envd
```

No macOS, se as permissões de gravação de tela ou acessibilidade precisarem de nova autorização após trocar o binário, siga [Restaure as permissões do macOS](../a13n-envd/computer-use.md#restore-macos-permissions-after-an-upgrade).
