---
title: Referência de memórias independentes
description: Crie memórias independentes de arquivos versionados ou de registros semânticos no Mem0, monte-as diretamente em threads do Service e gerencie o histórico de revisões.
---

Quando não precisar de um [Memory Space](memory.md) compartilhado, monte **memórias de arquivos** (árvores Markdown no PostgreSQL com histórico de revisões) ou **memórias de registros** (armazenamento vetorial semântico no Mem0) diretamente nas threads.

## Crie uma memória de arquivos

Crie um repositório de arquivos no PostgreSQL (requer a permissão `write`; `guidance.system_preset` aceita `"general"` ou `"journal"`):

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "Team conventions", "type": "postgres",
       "guidance": {"system_preset": "general", "custom": "Record decisions with their reason.", "timezone": "UTC"},
       "always_load": ["README.md"]}'
```

Para atualizar os metadados ou `always_load`, use `PATCH /api/v1/memories/{id}` com `If-Match`. Para excluir a memória, use `DELETE /api/v1/memories/{id}`.

### Arquivos e histórico

Inspecione, edite ou restaure arquivos versionados (até 64 KiB por arquivo e 32 MiB por memória):

| Endpoint                                              | Ação                                                                      |
| ----------------------------------------------------- | ------------------------------------------------------------------------- |
| `GET /api/v1/memories/{id}/files?prefix=` / `/{path}` | Lista caminhos de diretórios ou lê o conteúdo de um arquivo e seu ETag.   |
| `POST /api/v1/memories/{id}/files`                    | Cria um arquivo com `{path, content}`.                                    |
| `PUT` / `DELETE /api/v1/memories/{id}/files/{path}`   | Atualiza ou exclui um arquivo com o `If-Match` do próprio arquivo.        |
| `POST /api/v1/memories/{id}/files/move`               | Renomeia um arquivo com `{source, destination}` e o `If-Match` da origem. |
| `GET /api/v1/memories/{id}/revisions` / `/{seq}`      | Mostra o histórico de alterações e os trechos do diff.                    |
| `POST /api/v1/memories/{id}/revisions/{seq}/restore`  | Restaura uma revisão anterior em um novo commit.                          |

## Memórias de registros

1. **Crie um provedor de memória:** registre `mem0_platform` (`https://api.mem0.ai`) ou uma instância auto-hospedada de `mem0_oss` (`config.base_url`) com `POST /api/v1/memory-providers`. Verifique a conexão com `POST /api/v1/memory-providers/{provider_id}/test`.
2. **Crie a memória de registros:**

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "User facts", "type": "mem0_platform", "provider_id": "memprov_...",
       "guide": "Record one stable fact about the user per record."}'
```

### Leia e edite registros

No início da execução, `recall` (por padrão, `true`) inclui no contexto os registros mais relevantes, até o limite de `memory.recall_limit` (5 por padrão). Gerencie os registros diretamente em `/api/v1/memories/{id}/records`: `GET` para listar com paginação, `POST .../search` com `{query}` para buscar, `POST` com `{text}` para criar, `PUT .../{record_id}` com `{text}` para atualizar e `DELETE .../{record_id}` para excluir.

## Monte uma memória em uma thread

Vincule até 8 memórias independentes por thread usando o `If-Match` **da thread**, ou configure os padrões do agente em `agent.config.memory_mounts`:

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d '{"name": "team", "memory_id": "mem_...", "access": "write"}'
```

Com o [conjunto de ferramentas](tools.md#built-in-toolsets) `memory` habilitado, as montagens de arquivos oferecem `memory_file_*` ([ferramentas de arquivos](../a13n-harness/memory.md#what-the-model-gets)) e as montagens de registros oferecem `memory_record_*`. Montagens com acesso `read` oferecem apenas ferramentas de leitura e busca.
