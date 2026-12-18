---
title: Consulte resultados extensos da API
description: Consulte resumos compactos, seções específicas em Markdown e fragmentos com limite de bytes de recursos extensos do Service sem esgotar a janela de contexto.
---

Consulte as [convenções HTTP](http.md) para configurar a autenticação e siga o [guia de integração de conversas](connect-application.md) para fazer a primeira integração.

## Consulte resumos e detalhes específicos

Em históricos extensos, localize primeiro o registro e depois busque o campo de que precisa. Por exemplo:

```http
GET /api/v1/runs?status=failed&limit=10
GET /api/v1/runs/{run_id}?section=failure
GET /api/v1/runs/{run_id}/items?view=compact&kind=tool_call&state=failed
GET /api/v1/runs/{run_id}/items/{item_id}/content?ordinal={ordinal}&field=result&offset=0
```

Substitua os parâmetros pelo ID da execução retornada, pelo ID do item e pelo `ordinal` do próprio item. A consulta compacta começa pelo ordinal mais antigo, a menos que você informe `before` ou `after`. Avance com `next_before` ou `next_after`, inclusive quando uma página filtrada vier vazia. A consulta detalhada sem filtros retorna os itens mais recentes e todo o trecho final.

As listagens e as consultas de linhagem de execuções retornam metadados e `input_preview: {text, truncated}`, com até 200 pontos de código Unicode. Essas consultas não aceitam `view`; consulte `/runs/{run_id}` para obter os detalhes completos. As páginas de execuções de uma thread também aceitam `anchor=<run_id>` como ponto de partida, informam `total` e o `number` de cada item em ordem cronológica (a partir de um) e fornecem cursores para execuções mais antigas (`next_cursor`) e mais recentes (`previous_cursor`). Os resumos de uso já incluem o `run_number` de cada execução.

As consultas de revisões, modelos, entradas da caixa de entrada, itens de exibição, spans e detalhes de uma única execução aceitam `view=compact`. Se você omitir o parâmetro, a consulta usa `view=detailed`. As listas compactas retornam dez registros por padrão. Tanto as listas compactas quanto as páginas de busca de execuções podem terminar antes do previsto ao atingir o limite comum de 10.000 caracteres por resposta. Use o cursor retornado para avançar até não haver mais resultados.

Confira os metadados da resposta para saber se o conteúdo da prévia está completo:

- `truncated` indica que a prévia foi abreviada; `omitted_sections` lista os campos que podem ser consultados separadamente.
- `source_truncated` indica que o conteúdo foi abreviado antes de ser armazenado. A parte descartada não pode ser recuperada em consultas posteriores.
- `representation: fragment` retorna `text`, a versão do conteúdo (`version`), `next_offset` e `has_more`. Continue com o deslocamento e a versão retornados. O deslocamento é medido em pontos de código Unicode. Ao receber `409 conflict` com motivo `content_changed`, reinicie a leitura. Junte os fragmentos de JSON antes de interpretar o valor completo.
- Buscas literais com `query` retornam os trechos que correspondem ao termo, com contexto. Passe o `next_offset` retornado para encontrar as próximas ocorrências.

Escolha a consulta de acordo com a tarefa:

| Tarefa                                | Como consultar                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| ------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Editar uma configuração               | Consulte `section=all` de uma revisão ou um campo como `instructions`. O endpoint `/agent` de uma execução aceita as seções `original`, `effective` ou `overrides`, com `part` opcional para as duas primeiras seções. O endpoint `/compare` de uma revisão recebe `base_revision_id` e, opcionalmente, uma seção. Obtenha a configuração original completa e o ETag da revisão atual antes de editar. Preserve os campos que não precisam de alteração. |
| Inspecionar definições de ferramentas | Busque em `/toolsets/index`, `/connections/{connection_id}/tools/index` ou `/connector-providers/{provider_id}/apps/{app}/actions/index`. Chame o endpoint `/definitions` correspondente, repetindo `name` com até cinco nomes exatos. Confira `missing` e `oversized`. Para uma definição que exceda o limite, consulte um único nome e leia os fragmentos com controle de versão.                                                                      |
| Inspecionar um modelo                 | Faça uma busca compacta no catálogo de modelos, com filtros por recurso e paginação. Depois, selecione o provedor e o modelo exatos para obter características ou preços.                                                                                                                                                                                                                                                                                |
| Inspecionar um span de rastreamento   | Filtre as listas de rastreamentos por `status`, `kind` ou `tool_name`. Consulte `/traces/{trace_id}/spans/{span_id}/content?section=input` ou `section=output`. Para ler os próximos fragmentos, use a versão e o deslocamento.                                                                                                                                                                                                                          |

A consulta ao conteúdo de um span retorna apenas esse span. Se `items` vier vazio, o span não está no rastreamento. Se o span exceder o limite de 8 MiB por resposta do backend, a consulta retorna `413 payload_too_large`. Os dados de rastreamento disponíveis dependem da disponibilidade e da política de retenção do backend. Antes de enviar uma atualização, obtenha a configuração ou a definição original completa.
