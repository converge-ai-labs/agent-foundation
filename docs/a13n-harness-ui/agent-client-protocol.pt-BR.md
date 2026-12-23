---
title: Conecte um cliente ACP ao Harness UI
description: Use o Harness UI como agente ACP v1 no Zed ou JetBrains, ou inicie-o via stdio de outro programa sem aprovações interativas.
---

`a13n-harness-ui acp` disponibiliza o [Agent Client Protocol (ACP)](https://agentclientprotocol.com/) v1 via `stdin` e `stdout` no macOS, Linux e Windows. O processo usa a configuração local do Harness UI e persiste as threads em SQLite. Os diagnósticos saem em `stderr`.

## Conecte seu editor

Encontre o caminho absoluto do executável com `command -v a13n-harness-ui` no macOS ou Linux, ou com `(Get-Command a13n-harness-ui).Source` no PowerShell do Windows. O caminho absoluto funciona mesmo quando o editor usa outro `PATH`.

No Zed, adicione um agente personalizado às configurações:

```json
{
  "agent_servers": {
    "Harness UI": {
      "type": "custom",
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

No JetBrains AI Assistant, adicione um agente ACP personalizado. O exemplo vale para clientes configurados em `~/.jetbrains/acp.json`:

```json
{
  "agent_servers": {
    "Harness UI": {
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

Selecione **Harness UI** no cliente. Se o cliente oferecer **Set up Harness UI**, escolha essa opção para conectar um modelo e configurar um agente no terminal; em seguida, tente abrir a sessão novamente. Você também pode executar `a13n-harness-ui acp --setup` ou seguir o [Guia de configuração do Harness UI](setup.md). Depois da configuração, envie uma mensagem curta. No modo interativo, o Harness UI encaminha as solicitações de aprovação de ferramentas ao editor com as opções **Allow once** e **Reject once**, válidas para uma única chamada. As regras salvas permanecem como estavam.

Para escolher outra árvore de configuração, passe as opções globais antes de `acp`:

```json
"args": ["--config", "/absolute/path/to/a13n-harness-ui.yaml", "acp"]
```

Tanto `acp` quanto `acp --setup` aceitam as opções globais `--config`, `--data-root` e `--no-update-check`. Use os mesmos caminhos de dados e configuração no editor e no setup. O comando rejeita `--resume`, `--agent`, `--environment-mode` e `--environment-profile` na inicialização. O ACP seleciona a thread pelo protocolo e usa os padrões de agente e ambiente já configurados.

## Execute a partir de outro programa

Inicie `a13n-harness-ui acp --unattended` em um subprocesso com pipes para `stdin` e `stdout`. Conecte um cliente ACP v1 a esses pipes e leia os diagnósticos em `stderr`:

1. Chame `initialize`.
2. Chame `session/new` com o caminho absoluto `cwd` do workspace, ou `session/resume` com um ID de sessão existente e o primeiro diretório raiz local salvo. Se a retomada falhar, o servidor retorna um erro sem criar outra sessão.
3. Envie `session/prompt`, acompanhe as notificações `session/update` em tempo real enquanto aguarda a resposta e use `session/cancel` para interromper um turno ativo. Aguarde o resultado final da solicitação antes de tratar o texto transmitido como resposta definitiva.

Consulte as credenciais locais com `auth/status` e as opções do modelo com `session/options`. Em `session/new`, `session/load`, `session/resume` e `session/fork`, envie a lista completa `additionalDirectories` junto com `cwd`. Se omitir a lista, apenas `cwd` será usado. Selecione primeiro o modelo em `configOptions`. Para acrescentar instruções de texto, use `systemPrompt` com `mode: "append"`. Reenvie essas configurações ao reabrir a sessão. Os prompts aceitam imagens, áudio e recursos incorporados. O Harness UI não acessa links de recursos.

`session/status` indica `open` ou `saved`. `session/load` reproduz o texto e as chamadas de ferramentas; `session/resume` retoma a sessão sem reproduzi-los. `session/fork` abre uma cópia independente no mesmo `cwd`. Use `session/set_title` para alterar o título. `session/close` interrompe o turno atual e mantém a Thread. `session/archive` também a oculta da lista padrão. Use `session/list` com `archived: "only"` e depois `session/unarchive` para restaurá-la. `session/delete` exclui a Thread permanentemente.

O modo sem supervisão oculta ferramentas que exigem entrada externa ou têm permissão efetiva `ask` ou `deny`. As ferramentas MCP configuradas e as demais ferramentas não interativas seguem suas permissões normais. O shell permanece disponível quando autorizado. Se a revisão de um comando exigir aprovação humana, a chamada da ferramenta falha. Uma thread com decisão pendente só pode iniciar outra execução após você resolver a pendência na TUI ou na WebUI. Para enviar uma única mensagem sem interface, use [`a13n-harness-ui run`](command-reference.md#run), que sempre roda sem supervisão.

## Use o perfil a13n

Um cliente ACP padrão pode mostrar o andamento das ferramentas, diffs de arquivos que correspondem ao workspace local, títulos de sessões, comandos disponíveis e uso observado. Clientes compatíveis com avisos, compactação e subagentes do ACP podem solicitar esses recursos durante `initialize`.

### Inspecione a sessão atual

Digite `/status`, `/context`, `/usage`, `/tools`, `/work`, `/subagents`, `/executions` ou `/config` em uma sessão ACP interativa. Esses comandos consultam a thread atual sem chamar o modelo nem adicionar mensagens ao histórico. `/usage root` limita os totais ao agente principal; `/usage subagents` mostra os descendentes. Sessões sem supervisão exigem que o cliente habilite explicitamente os comandos de barra.

Para inspeção programática, chame `_a13n/inspect` com o `sessionId` aceito. Por exemplo, use `sections: ["context", "usage", "inventory"]` para consultar a ocupação do contexto, o uso acumulado observado da thread e o inventário. A mesma requisição aceita consultas a `transcript`, `savedOutput` e `childOutput`. Use os cursores e as referências de saída salva retornados pelo servidor. A consulta pode ocorrer enquanto uma solicitação estiver em execução.

### Negocie atualizações estruturadas

A resposta de `initialize` anuncia `dev.a13n.harness-ui` (`version: 2`) e seus recursos. O ACP padrão permanece em `protocolVersion: 1`. Clientes que conhecem o perfil podem enviar estas `clientCapabilities` em `initialize`:

```json
{
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "events": true,
      "contextBreakdown": true,
      "slashCommands": true
    }
  }
}
```

O campo `version` é opcional nas requisições; se informado, deve ser `2`. `events` ativa `_a13n/event`, relatórios detalhados de uso e atualizações de citações. Uma atualização de citação é um `agent_message_chunk` vazio com o `messageId` nativo do texto anotado. `contextBreakdown` inclui a divisão opcional por caracteres de texto. `slashCommands` ativa comandos locais em sessões sem supervisão. Mesmo sem essas opções, o cliente pode usar atualizações ACP padrão e consultar `_a13n/inspect`.

Use `usage_update` para exibir a janela de contexto atual e o custo acumulado conhecido em USD. O campo `usage` do resultado mede o turno atual. Os totais da thread nos metadados do perfil separam o uso do agente principal e dos descendentes e indicam custos de modelo desconhecidos. As partes do relatório descrevem variações; para exibir os dados agregados, use os totais de thread reportados.

Para enviar orientações identificadas, informe um novo `turnId` e os `inputIds` de cada bloco no namespace do perfil no `_meta` da solicitação. `_a13n/input_accepted` confirma que uma entrada chegou à solicitação principal. `_a13n/steer` endereça o turno aberto com `sessionId`, `turnId`, `inputId` e `text`. Se a conexão cair ou a entrega retornar `delivery: "unknown"`, não reenvie a orientação. Em caso de sucesso, os metadados do perfil no resultado identificam a resposta gravada em `finalMessage`, quando disponível.

### Informe servidores MCP por sessão

A cada abertura, informe em `mcpServers` os servidores confiáveis via stdio, Streamable HTTP ou SSE. Use HTTPS para servidores remotos. Endereços de loopback aceitam HTTP com cabeçalhos de autorização. Os servidores iniciam sob demanda durante o Run.

**Com `--unattended`, omitir `unattendedSafeMcpServers` permite iniciar todos os servidores fornecidos.** Envie `[]` para bloquear todos ou liste os nomes permitidos como no exemplo. As permissões das ferramentas continuam em vigor e os servidores não podem solicitar intervenção humana. Veja os servidores excluídos em `omittedMcpServers`:

```json
{
  "cwd": "/absolute/path/to/workspace",
  "mcpServers": [
    { "name": "repo-tools", "command": "/absolute/path/to/mcp-server", "args": [], "env": [] }
  ],
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "unattendedSafeMcpServers": ["repo-tools"]
    }
  }
}
```

`_meta["dev.a13n.harness-ui"].omittedMcpServers`: `[{"name": "...", "reason": "unattended_safety_not_declared"}]`

Para gerenciar projetos, threads e caixa de entrada, use separadamente o [endpoint MCP de gerenciamento da WebUI](http-api.md#manage-projects-threads-and-inbox-over-mcp).

> [!WARNING]
> O processo ACP roda no ambiente configurado para o Harness UI, fora do alcance das regras de sandbox do editor. Informe apenas comandos MCP stdio confiáveis, pois eles rodam diretamente no host ACP.
