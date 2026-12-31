---
title: API HTTP
description: Integre scripts e aplicações à API HTTP da WebUI e ao MCP de gerenciamento para criar threads, orientar execuções, publicar na caixa de entrada e acompanhar eventos.
---

O servidor WebUI oferece uma API HTTP em JSON, canais WebSocket e um endpoint MCP de gerenciamento para automação programática. Autentique-se com a chave da instância (`Authorization: Bearer $HUI_API_KEY`) e consulte `/api/openapi.json` ou `/reference/harness-ui-openapi.json` para ver o schema completo.

## Gerencie projetos, threads e caixa de entrada pelo MCP

Conecte um cliente MCP com transporte Streamable HTTP a `$HUI_URL/api/automation/mcp` com `Authorization: Bearer <instance-key>`:

- **Projetos e threads:** use `list_projects`, `get_project` e `create_project` para gerenciar projetos; `list_threads` e `get_thread(thread_id)` para consultar conversas; `create_thread(prompt, project_id?)` para iniciar uma conversa; e `send_thread_message(thread_id, message)` para iniciar uma execução em uma thread ociosa ou orientar a execução ativa. Filtre `list_threads` por projeto (`project_id` ou `projectless`), coordenador responsável (`coordinator_thread_id`) ou atividade (`active_only`: `true` para ativas, `false` para inativas). Crie um coordenador com o ID do projeto e `coordinator: true`. Para interromper uma execução, leia seu `receipt_id` ativo com `get_thread`, chame `stop_thread(thread_id, expected_receipt_id)` e confira o encerramento com `get_thread`.
- **Publicar na caixa de entrada:** chame `post_to_inbox(thread_id, kind, title, message)` com o `thread_id` de uma conversa comum, de um coordenador ou do Bot, `kind` (`result`, `needs_human` ou `milestone`) e uma `message` em Markdown que faça sentido por si só. A chamada retorna o `item_id` da [Caixa de entrada](webui.md#read-your-inbox), sem adicionar um turno à conversa ou iniciar uma execução. Requer `inbox.enabled`; consulte [Rotas HTTP da caixa de entrada](#inbox).

## Crie uma thread e envie uma mensagem

Salve o exemplo como `conversation.sh` (requer `HUI_URL` e `HUI_API_KEY`):

```bash title="conversation.sh"
#!/usr/bin/env bash
set -euo pipefail
: "${HUI_URL:?Set the listener origin}"
: "${HUI_API_KEY:?Set the instance key}"

api() {
  local path=$1
  shift
  curl --silent --show-error --fail-with-body \
    -H "Authorization: Bearer $HUI_API_KEY" \
    "$HUI_URL$path" "$@"
}

api /api/setup | jq .
api /api/selectors | jq .
thread=$(api /api/threads -H 'Content-Type: application/json' \
  --data '{"title":"API conversation"}')
thread_id=$(jq -er '.thread_id' <<<"$thread")
printf 'Thread: %s\n' "$thread_id"

receipt=$(api "/api/threads/$thread_id/submit" \
  -H 'Content-Type: application/json' \
  --data '{"parts":["Reply with one short greeting. Do not use tools."]}')
receipt_id=$(jq -er '.receipt_id' <<<"$receipt")
printf 'Receipt: %s\n' "$receipt_id"

while true; do
  operation=$(api "/api/operations/$receipt_id")
  status=$(jq -er '.status' <<<"$operation")
  case "$status" in
    preparing|running) sleep 1 ;;
    completed|suspended|failed|cancelled) break ;;
    *) printf 'Unexpected status: %s\n' "$status" >&2; exit 1 ;;
  esac
done

jq '{status, outcome, failure}' <<<"$operation"
api "/api/threads/$thread_id/transcript" | jq .
if [[ "$status" == suspended ]]; then
  api "/api/threads/$thread_id/decisions" | jq .
fi
```

### Associe a conversa a um projeto

Escolha um `project_id` em `GET /api/selectors` e passe-o ao criar a thread:

```json
{"title":"Repository conversation","defaults":{"project_id":"project-main"}}
```

Use `GET /api/threads/{thread_id}/configuration` para conferir os diretórios de trabalho selecionados antes de enviar a tarefa.

### Altere uma operação em andamento

- **Orientar:** `POST /api/operations/{receipt_id}/steer` com `{"parts":["Focus on the configuration files."]}`.
- **Cancelar:** `POST /api/operations/{receipt_id}/cancel`.
- **Execuções de ferramentas:** liste com `GET /api/threads/{thread_id}/tool-executions` e cancele com `POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel`.

### Responda a execuções de ferramentas externas

Use a API do proprietário para listar execuções externas abertas: `GET /api/threads/{thread_id}/tool-executions?kind=external&active=true`. Cada entrada externa inclui `external.kind`, `external.awaiting_response` e `external.arguments`.

Envie `POST /api/threads/{thread_id}/tool-executions/{execution_id}/respond` com `{"status":"succeeded","value":{"answers":{"Which option?":"Option label"}}}` para responder a uma pergunta ou `{"status":"failed","error":"Reason"}` para indicar falha. A resposta aceita entra na fila da execução ativa, aguarda uma decisão bloqueante ou inicia nova execução em uma thread ociosa. Repetir a mesma resposta normalizada retorna `200`. Enviar outra resposta a uma execução resolvida ou dispensada retorna `409`. Threads arquivadas rejeitam respostas.

`POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel` dispensa imediatamente uma execução externa aberta sem reativar o agente. Convidados com acesso compartilhado não podem inspecionar nem resolver execuções externas.

## Ambiente válido para uma única execução

Altere o ambiente, o modelo ou as opções de raciocínio em uma única chamada `/submit`, mantendo a configuração salva da thread:

```json
{
  "parts": ["Review this project"],
  "environment": {
    "environment_profile_id": "environment-sandbox",
    "local_roots": ["/absolute/path/to/code"],
    "environment_bindings": [],
    "default_environment": "code"
  }
}
```

Passe o alias do diretório em `default_environment`. O caminho `/absolute/path/to/code` gera `code`. As seleções salvas `workspace` e `workspace-N` continuam apontando para diretórios locais pela posição.

`/submit` também aceita `model_id`, `thinking`, `fast` e `reasoning_mode` opcionais.

### Entradas com partes ordenadas

As rotas `/submit` e `/steer` da thread principal aceitam strings ordenadas e IDs de anexos enviados em `parts`:

```json
{
  "parts": [
    "Compare ",
    {"attachment_id": "attachment-first"},
    " with ",
    {"attachment_id": "attachment-second"}
  ]
}
```

Envie os anexos antes, com `POST /api/threads/{thread_id}/attachments`.

## Endpoints comuns

### Decisões, histórico e ciclo de vida

| Rota                                            | Finalidade                                                   |
| ----------------------------------------------- | ------------------------------------------------------------ |
| `GET /api/threads/{id}/decisions`               | Lista perguntas, aprovações e ferramentas externas pendentes |
| `POST /api/threads/{id}/decisions`              | Envia respostas às decisões                                  |
| `GET /api/threads/{id}/inputs` / `/transcript`  | Pagina turnos do usuário e o histórico completo de mensagens |
| `DELETE /api/threads/{id}?expected_version=<v>` | Exclui permanentemente uma thread principal ociosa           |

### Edite recursos reutilizáveis

Leia e atualize arquivos YAML com `GET/PUT /api/configuration/sources/{path}` (por exemplo, `devices/build.yaml` ou `web_providers/research.yaml`) e gerencie os segredos com `/api/auth/keys`.

### Mude a configuração salva de uma thread

Use `PATCH /api/threads/{id}/configuration` ou visualize e aplique os padrões do projeto.

### Bot

Gerencie a conversa e o estado do Bot de funcionamento contínuo em `/api/bot/*`. Consulte [Bot](bot.md).

### Caixa de entrada

Leia e resolva itens publicados por agentes em `/api/inbox/*` (consulte [Leia sua caixa de entrada](webui.md#read-your-inbox)). `GET /api/inbox` retorna `unread_count` e `unread_by_group` para todos os itens abertos, independentemente da paginação. Envie `{"group":"needs_you"}` para perguntas ou `{"group":"updates"}` para resultados e marcos. `POST /api/inbox/mark-read` marca como lidos os itens do grupo selecionado; `POST /api/inbox/mark-done` também move todos os itens abertos desse grupo para concluídos. Ambas as rotas retornam `204 No Content`, abrangem todas as páginas e preservam os outros grupos.

### Coordenadores, MCP e ferramentas do host

- **MCP e conectores:** consulte ou encerre clientes MCP retidos, responda a [Solicitações de entrada humana de servidores MCP](mcp.md#human-input-from-mcp-servers) e gerencie conectores OAuth por `/api/mcp/*` e `/api/connectors/*`.
- **Arquivos, Git e terminal do host:** com o compartilhamento do computador ativo, navegue pelos arquivos (`GET /api/host/files`), consulte diffs do Git (`GET /api/host/git/diff`) e abra terminais (`POST /api/host/terminals`).

## Inspeção de memória

Consulte os arquivos de memória global e de projeto e as execuções de organização automática em `/api/memory/*`.
