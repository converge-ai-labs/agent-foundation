---
title: Gerencie o Service via MCP
description: Conecte o Claude Code, o Cursor ou clientes MCP personalizados ao endpoint MCP integrado do Service para consultar, configurar e depurar recursos do workspace.
---

Conecte um cliente compatível com MCP ao Service para gerenciar os recursos do workspace e inspecionar execuções. Comece listando os agentes ou pesquisando na documentação instalada. Depois, use a mesma conexão para consultar um recurso e atualizá-lo com o ETag retornado.

## Conecte-se com uma chave do workspace

Você precisa de um processo do Service que disponibilize a API (`control` ou `all`), de uma URL acessível e de uma [chave de API do workspace](identity.md#api-keys) com permissão para as operações desejadas. Processos que atuam apenas como workers não disponibilizam o MCP.

1. Adicione ao cliente uma conexão MCP do tipo **Streamable HTTP**.
2. Defina a URL da conexão como a origem do Service seguida de `/api/v1/mcp/`.
3. Guarde a chave do workspace no armazenamento de segredos do cliente e envie-a como token Bearer.
4. Conecte-se e descubra as ferramentas disponíveis. Chame `search_documents` ou uma ferramenta de listagem de agentes para confirmar que a conexão funciona.

Adapte os dados de conexão abaixo ao formato de configuração do cliente e substitua a chave de exemplo:

```json
{
  "url": "https://service.example.com/api/v1/mcp/",
  "headers": {"Authorization": "Bearer REPLACE_WITH_WORKSPACE_KEY"}
}
```

A descoberta e a chamada de ferramentas usam exclusivamente uma chave de API do workspace nos cabeçalhos da conexão para autenticação. O Service rejeita cookies do navegador. Envie os segredos nos cabeçalhos da conexão. A chave mantém o escopo e as permissões do workspace. Se você informar `X-Workspace-ID`, indique esse mesmo workspace.

Se a implantação estiver atrás de um proxy, defina `server.public_url` como a URL externa do Service e preserve o cabeçalho Host público. O MCP verifica Host e Origin com base na configuração de entrada. Como as requisições não mantêm estado, as réplicas dispensam afinidade de sessão MCP e uma segunda instância do runtime do Service.

## O que o MCP disponibiliza

Escolha o transporte de acordo com a tarefa:

| Tarefa                                                                                                                                     | Transporte                                                                               |
| ------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------- |
| Gerenciar agentes, revisões, modelos, provedores, skills, conexões, ambientes, memórias, metadados de ativos e assinaturas de webhooks     | MCP                                                                                      |
| Configurar agendamentos, visualizar horários previstos, ativar, pausar, arquivar, disparar manualmente e consultar o histórico de disparos | MCP; consulte [agendamentos](schedules.md)                                               |
| Consultar sessões, threads, itens da caixa de entrada, execuções, tentativas, conteúdo exibido, uso, traces e spans                        | MCP                                                                                      |
| Enviar ocorrências e consultar ocorrências ou o histórico de análises                                                                      | MCP; consulte [problemas de execução](inspect-runs.md#find-and-improve-execution-issues) |
| Pesquisar na documentação incluída                                                                                                         | MCP `search_documents`                                                                   |
| Enviar dados de entrada ao agente, retomar, cancelar ou aguardar uma execução ou acompanhar a saída ao vivo via SSE                        | HTTP direto                                                                              |
| Enviar ou baixar arquivos e conteúdo binário bruto                                                                                         | HTTP direto                                                                              |
| Administrar organizações, membros ou permissões; fazer login pelo navegador e realizar fluxos OAuth                                        | HTTP direto                                                                              |
| Revisar ocorrências, preparar o Finding Agent ou iniciar uma análise                                                                       | HTTP direto                                                                              |

Consulte a lista de ferramentas da sua implantação para obter os nomes e esquemas exatos. As ferramentas correspondem às operações explicitamente habilitadas para MCP na especificação OpenAPI consolidada da implantação, inclusive as extensões habilitadas da distribuição. Os nomes derivam dos IDs das operações. Novas rotas HTTP só aparecem após a habilitação explícita. O MCP não concede permissões nem poderes de aprovação adicionais. Por exemplo, para gerenciar assinaturas, você precisa da permissão `admin` do workspace.

## Consulte e atualize recursos

Pratique com uma memória independente que você possa editar:

1. Localize as ferramentas de consulta e atualização de memórias.
2. Consulte a memória pelo ID. Guarde `body.id` e o valor exato de `headers.etag`, incluindo as aspas.
3. Chame a ferramenta de atualização com o ID, o ETag em `expected_version` e a alteração em `request_body`.
4. Consulte a memória novamente e confira o guia salvo.

Por exemplo, os argumentos de atualização abaixo fazem com que a memória volte a herdar o guia padrão da implantação. Substitua os dois valores de exemplo pelos valores retornados na consulta:

```json
{
  "memory_id": "mem_REPLACE_WITH_RETURNED_ID",
  "expected_version": "mem_REPLACE_WITH_RETURNED_ID:1",
  "request_body": {"guide": null}
}
```

Os argumentos de caminho e de consulta mantêm os nomes usados em HTTP. Os argumentos de cabeçalho usam snake_case em minúsculas: `Idempotency-Key` passa a ser `idempotency_key`. A pré-condição `If-Match` usa `expected_version`, que aceita `{id}:{version}` (`{key}:{version}` para modelos), com ou sem aspas. As ferramentas não aceitam mais os nomes originais dos cabeçalhos HTTP como argumentos. Um argumento desconhecido gera um erro com a lista de nomes aceitos.

O corpo JSON fica em `request_body`. Omitir esse campo, enviar um objeto vazio e informar `null` explicitamente têm significados distintos. Se o corpo aceitar apenas um objeto vazio, como no comando `enable` de um agendamento, você pode omiti-lo. Nesse caso, o MCP envia `{}`.

Os resultados das ferramentas da API contêm `status`, `headers` e o `body` JSON original. Quando presentes, os cabeçalhos `etag`, `x-request-id` e `retry-after` aparecem em minúsculas. Uma resposta `204` vazia tem `body: null`. A paginação permanece em `body`. Falhas HTTP geram erros de ferramenta com a mesma estrutura de erro do Service.

Se `expected_version` estiver ausente, o Service retorna `428`. Se estiver desatualizado, retorna `412`. Consulte o recurso modificado e ajuste sua edição à versão atual antes de tentar novamente. O MCP não repete operações de gravação nem cria chaves de idempotência. Se a resposta se perder, consulte o recurso para verificar se a alteração foi salva.

## Inspecione uma execução que falhou

1. Localize as ferramentas de consulta de execuções e consulte a execução pelo ID. Se precisar localizá-la primeiro, consulte as sessões ou threads.
2. Examine as tentativas e o conteúdo exibido para identificar onde a execução parou. Confira também o status da execução, pois ela pode ter se recuperado após uma tentativa malsucedida.
3. Consulte o trace e os spans da execução para diagnosticar o problema. Ao pedir ajuda a um operador, tenha em mãos o ID da execução e o erro relevante.

Essas consultas preservam as permissões de workspace, os filtros por tenant e a ocultação de dados da API HTTP. Use HTTP direto para retomar ou cancelar o trabalho e SSE para acompanhar a saída em tempo real. O guia de [monitoramento](monitoring.md#troubleshoot-a-request-or-run) explica os campos de diagnóstico.

## Pesquise na documentação instalada

Chame `search_documents` com palavras-chave, um `limit` de 1 a 10 e `language` (`en` por padrão, ou `zh-CN`):

```json
{"query": "upload skill", "limit": 3, "language": "en"}
```

Confira a versão instalada, o documento de origem, o caminho dos títulos de seção, as linhas do arquivo e o trecho de texto em cada resultado. `truncated` indica que parte dos resultados ou do trecho ficou de fora. Um array `results` vazio indica que não houve correspondência. Refine as palavras-chave se a busca for abrangente demais.

A busca funciona offline sobre os títulos, os cabeçalhos e os arquivos Markdown incluídos na versão instalada do Service. Ela dispensa modelos e buscas na web. Links para fora de `docs/a13n-service/` podem apontar para outra versão. O pacote inclui a página inicial da referência da API; as páginas de operações geradas ficam no site. Consulte `/api/v1/openapi.json` da implantação para obter o esquema HTTP completo.

## Envie e baixe arquivos via HTTP

Para importar uma skill, envie os bytes do ZIP via HTTP e, em seguida, use o MCP para a operação JSON no recurso. Seu cliente precisa de acesso a HTTP ou ao shell e de uma chave com as permissões necessárias.

Defina `A13N_SERVICE_URL` como a origem do Service, `A13N_API_KEY` como a chave do workspace e `UPLOAD_KEY` como uma chave nova para este envio. Guarde `UPLOAD_KEY` para eventuais novas tentativas. Com um [pacote de skill](skills.md#add-a-skill) `release-notes.zip` válido na máquina local, execute:

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: $UPLOAD_KEY" -F file=@release-notes.zip
```

Pegue `upload_id` da resposta e passe-o à ferramenta MCP de criação de skills que você encontrou:

```json
{"request_body": {"source": {"kind": "upload", "upload_id": "upl_REPLACE_WITH_UPLOAD_ID"}}}
```

Para baixar uma revisão, atribua a `SKILL_ID` e `REVISION_ID` os identificadores retornados. Escolha um nome de arquivo de saída diferente do ZIP original para não sobrescrevê-lo:

```sh
curl --fail-with-body \
  "${A13N_SERVICE_URL%/}/api/v1/skills/$SKILL_ID/revisions/$REVISION_ID/content" \
  -H "Authorization: Bearer $A13N_API_KEY" -o downloaded-release-notes.zip
```

Consulte [Uploads e arquivos](files-and-webhooks.md#uploads) para ver limites de envio e como anexar arquivos a mensagens.

## Execute um agente e acompanhe o resultado via HTTP

Selecione um agente via MCP e envie sua entrada via HTTP. Defina `AGENT_ID` com o ID do agente e `MESSAGE_KEY` com uma chave nova para esta mensagem. A chave do workspace precisa autorizar a execução. Reutilize `MESSAGE_KEY` apenas ao reenviar a mesma solicitação:

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$AGENT_ID\",\"input\":{\"content\":[{\"type\":\"text\",\"text\":\"Summarize these notes.\"}]}}"
```

Salve `thread.id` como `THREAD_ID` e `entry.id` como `ENTRY_ID`. Enquanto a entrada estiver na fila, `run` na resposta pode ser nulo. Consulte a entrada até que `assigned_run_id` identifique a execução. Então, atribua o valor a `RUN_ID` e consulte a execução:

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"
```

`assigned_run_id` identifica a execução que processa aquele item da fila de entrada. Consulte a execução periodicamente até que chegue a um estado estável e que o item passe a `consumed`. Se o status for `completed`, leia `output`. Se for `waiting`, colete a resposta, a aprovação ou o resultado de ferramenta solicitado e retome a execução explicitamente. Trate `failed` e `cancelled` separadamente. Continuações e retomadas podem iniciar novas execuções. Acompanhe cada item de entrada e sua execução ao longo da conversa. A execução continua mesmo se o cliente se desconectar.

Para ver a saída em tempo real, acompanhe o [fluxo da sessão](stream-and-read-results.md#follow-a-session-stream). Consulte a [integração de aplicações](connect-application.md) para ver o fluxo HTTP completo e as opções de SDK.

## Ferramentas internas do agente

[Consulte a referência das ferramentas internas da plataforma](platform-tools.md#internal-agent-tools).

## Nomes e prefixos das ferramentas

Use **Tool prefix** no formulário de conexão do Console (`config.tool_prefix` na API). **Automatic** usa o nome da conexão para definir o prefixo ao salvar. Use um prefixo personalizado para distinguir contas do mesmo provedor ou selecione **None (raw names)** para manter os nomes originais. Conexões recém-vinculadas a um agente herdam esse ajuste por padrão. A publicação de uma revisão do agente fixa o prefixo efetivo.

Uma ferramenta exposta diretamente ou pela descoberta nativa usa um nome como `openviking_write`. O Tool Search via proxy automático usa `openviking` como grupo e `write` como nome local. Em grupos configurados manualmente, o grupo substitui um prefixo herdado. Um prefixo personalizado só é mantido se for diferente do nome do grupo.

Use o nome original do servidor, `write`, em `tools` na seleção de conexão, em `config.object_ref_tools` e no mapa `permissions` da seleção. O prefixo não muda a identidade de permissão `mcp/<connection-id>/write`.
