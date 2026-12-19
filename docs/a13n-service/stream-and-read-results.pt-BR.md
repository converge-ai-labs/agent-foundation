---
title: Acompanhe e consulte resultados
description: Assine streams SSE de sessões e threads do Service em tempo real, correlacione entradas da caixa de entrada com execuções e reconstrua o estado da conversa após reconectar.
---

Use este guia depois de [enviar uma tarefa pela sua aplicação](connect-application.md). Guarde os IDs da sessão, da thread e do item da caixa de entrada retornados na confirmação. Para obter o resultado final, leia a saída salva da execução. Se a interface precisar mostrar o andamento, acompanhe também o stream da sessão. A execução continua quando um cliente que a acompanha se desconecta.

## Resultados

Consulte `GET /runs/{run_id}` e escolha a próxima ação de acordo com `status`:

| Status                | O que fazer                                                                            |
| --------------------- | -------------------------------------------------------------------------------------- |
| `accepted`, `running` | Continue acompanhando a execução.                                                      |
| `completed`           | Leia `output`, que contém texto ou JSON conforme `output_spec`.                        |
| `waiting`             | Leia `pending` e envie todas as respostas necessárias para retomar a execução.         |
| `failed`              | Inspecione `failure.code` e `failure.message`.                                         |
| `cancelled`           | Consulte o histórico salvo antes de continuar a conversa ou criar uma thread derivada. |

Para cada mensagem enviada, confirme qual execução consumiu o item da caixa de entrada (`assigned_run_id` + `consumed`). Um item atribuído pode voltar a `pending` se a execução não o incorporar, e a mesma thread pode ter outras execuções depois.

Use `/runs/{run_id}/items` para consultar o histórico na ordem de exibição. A resposta traz os itens recentes e o indicador `complete`. Para voltar no histórico, passe a posição ordinal do primeiro item em `before`. Para avançar, use `after`. Campos maiores que 32 KiB usam `content_refs`. Consulte o conteúdo salvo em `/runs/{run_id}/contents/{content_id}`. Cada campo armazena no máximo 16 MiB, e `truncated` indica que só o início foi salvo. O Console usa essas referências para exibir o conteúdo completo ou salvo.

Para diagnosticar uma execução, consulte `/runs/{run_id}/agent` para ver a configuração usada, `/lineage` para ver as execuções anteriores na linhagem e `/attempts` para entender a execução inicial, a recuperação ou a transferência entre workers. `/threads/{thread_id}/runs` lista as execuções da mais recente para a mais antiga. `current_run_id` identifica a execução ativa; `last_run_id` identifica a última execução encerrada, cujo histórico serve de ponto de partida para continuar.

## Acompanhe o stream de uma sessão

Use `GET /sessions/{session_id}/stream` para acompanhar a sessão inteira em tempo real. A cada conexão, o stream SSE parte do estado atual, sem cursor de reconexão.

| Evento      | Ação do cliente                                                                                                                                                             |
| ----------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread`    | Substitua a thread e as execuções atual e anterior indicadas pelo evento.                                                                                                   |
| `items`     | Substitua os itens da execução a partir da posição ordinal `first`, mantendo os itens definitivos anteriores. Continue a exibição em tempo real a partir de `continuation`. |
| `delta`     | Aplique a saída provisória à exibição da execução.                                                                                                                          |
| `gap`       | Sinalize a lacuna na saída e aguarde o próximo quadro `items` para preenchê-la.                                                                                             |
| `app_ready` | Habilite os [MCP Apps](mcp-apps.md#mcp-apps-for-embedding-applications) indicados.                                                                                          |

Um quadro `items` com `complete: true` contém o conteúdo final a exibir. Consulte o status da execução para saber como ela terminou. Ao reconectar, descarte as visualizações incompletas e reconstrua as execuções ativas a partir do novo snapshot. Consulte `/runs/{run_id}/items` para as execuções que terminaram durante a desconexão. Ignore nomes de eventos desconhecidos.

Ao reconectar, use backoff com variação aleatória e limite de 30 segundos. Para respostas 429 ou 503, respeite `Retry-After`. Para outras respostas 4xx ou quadros inválidos, inspecione e corrija a requisição ou o payload antes de tentar novamente. O stream fornece atualizações provisórias; os itens salvos compõem o registro durável do conteúdo exibido. Os esquemas dos quadros são exportados em `proto/a13n-service/session-stream.schema.json`.
