---
title: Convenções HTTP
description: Cabeçalhos de autenticação, roteamento por workspace, repetição de requisições com Idempotency-Key, atualizações condicionais com ETag, paginação por cursor e erros estruturados na API HTTP do Service.
---

Todas as rotas da API JSON do Service ficam sob `/api/v1`. O esquema OpenAPI fica em `/api/v1/openapi.json` e a interface interativa, em `/api/v1/docs`. Os corpos de requisição rejeitam campos desconhecidos, as datas e horas seguem o RFC 3339 e os IDs de recursos têm prefixos por tipo (`ws_`, `ap_`, `sk_`, `sess_`, `thread_`, `run_`; os modelos usam o campo `key`).

## Autenticação

Defina `A13N_SERVICE_URL` com a URL base da implantação (por exemplo, `https://service.example.com`) e `A13N_API_KEY` com uma [chave de API](identity.md#api-keys) do workspace. Envie a chave como token Bearer:

```sh
curl -i "${A13N_SERVICE_URL%/}/api/v1/agents" -H "Authorization: Bearer $A13N_API_KEY"
```

Clientes no navegador que usam cookies de login (`/api/v1/auth/login`) precisam incluir `X-CSRF-Token` nas requisições com métodos diferentes de `GET`, `HEAD` e `OPTIONS`. O cabeçalho `Origin` deve corresponder a `server.public_url`. O gerenciamento de contas, a emissão de chaves e os convites exigem uma sessão de login.

### Workspace

- **Chave de API:** seleciona automaticamente o workspace ao qual está vinculada, sem cabeçalho adicional.
- **Sessão de login:** envie `X-Workspace-ID: ws_...` nas rotas do workspace (`/agents`, `/threads`, `/runs` etc.).

## Controle de concorrência

Use `If-Match` nas gravações condicionais para evitar sobrescrever alterações feitas por outros clientes:

1. Consulte o recurso com `GET` e copie o cabeçalho `ETag` da resposta, incluindo as aspas.
2. Envie `If-Match: "<id>:<version>"` nas requisições `PATCH` / `PUT` / `DELETE`. A ausência do cabeçalho retorna `428 precondition_required`. Se a versão estiver desatualizada, a resposta será `412 precondition_failed`: consulte o recurso novamente antes de tentar outra vez.

```sh
ETAG='"ap_example:1"'
curl -i -X PATCH "${A13N_SERVICE_URL%/}/api/v1/agents/ap_example" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $ETAG" \
  -d '{"description": "Answers billing questions"}'
```

As edições na caixa de entrada e as alterações nas montagens de ambientes ou memórias usam o ETag **da thread**. O ETag de um modelo usa a chave do modelo em vez do ID.

As visualizações de memória, de Memory Space e da política de organização de uma memória independente retornam `Cache-Control: no-store`. Use o `ETag` da resposta para alterar a configuração. O uso de arquivos e o progresso do agendador podem mudar sem que o ETag mude. Consulte a visualização novamente quando precisar desses dados.

## Requisições idempotentes

Envie um `Idempotency-Key` exclusivo (de 1 a 512 caracteres ASCII visíveis) em requisições `POST` para `/threads`, `/threads/{id}/inbox`, `/runs/{id}/fork`, `/runs/{id}/resume`, `/schedules`, `/schedules/{id}/dispatch`, `/finding-analyses` e `/uploads`. Se a resposta se perder, repita a requisição com a mesma chave e exatamente o mesmo corpo. A repetição retorna `200`; reutilizar a chave com um payload diferente retorna `409` `idempotency_key_reused`.

## Paginação, streams e erros

- **Paginação por cursor:** envie `limit` (`1`–`100`, padrão `50`) e siga `next_cursor`, mantendo os mesmos filtros da consulta até que `next_cursor` seja `null`.
- **Streams SSE:** assine `GET /api/v1/sessions/{session_id}/stream` ([acompanhe o stream de uma sessão](stream-and-read-results.md#follow-a-session-stream)) ou consulte os resultados em partes de tamanho limitado ([leia resultados grandes da API](reading-api.md)).
- **Erros:** trate cada caso pelo `error.code` (`invalid_argument` 400, `unauthenticated` 401, `forbidden` 403, `not_found` 404, `already_exists` / `conflict` 409, `precondition_failed` 412, `payload_too_large` 413, `disabled` 422, `precondition_required` 428, `rate_limited` 429 com `Retry-After`, `internal` 500, `unavailable` 503) e guarde `X-Request-Id` (`error.request_id`) para diagnóstico.
