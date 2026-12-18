---
title: Referencia de memorias independientes
description: Crea memorias de archivos con control de versiones y memorias de registros semánticos con Mem0, móntalas en hilos de Service y gestiona su historial de revisiones.
---

Si no necesitas un [Memory Space](memory.md) compartido, monta memorias independientes directamente en los hilos. Puedes elegir entre **memorias de archivos**, con árboles de archivos Markdown e historial de revisiones en PostgreSQL, y **memorias de registros**, con almacenamiento vectorial semántico en Mem0.

## Crea una memoria de archivos

Crea un almacén de archivos en PostgreSQL. Necesitas el permiso `write`. El campo `guidance.system_preset` acepta `"general"` o `"journal"`:

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "Team conventions", "type": "postgres",
       "guidance": {"system_preset": "general", "custom": "Record decisions with their reason.", "timezone": "UTC"},
       "always_load": ["README.md"]}'
```

Para actualizar los metadatos o `always_load`, usa `PATCH /api/v1/memories/{id}` con `If-Match`. Para eliminar la memoria, usa `DELETE /api/v1/memories/{id}`.

### Archivos e historial

Puedes consultar, editar o restaurar archivos con control de versiones. El límite es de 64 KiB por archivo y 32 MiB por memoria:

| Endpoint                                              | Acción                                                                             |
| ----------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `GET /api/v1/memories/{id}/files?prefix=` / `/{path}` | Enumera las rutas del directorio o consulta el contenido del archivo y su ETag     |
| `POST /api/v1/memories/{id}/files`                    | Crea un archivo con `{path, content}`                                              |
| `PUT` / `DELETE /api/v1/memories/{id}/files/{path}`   | Actualiza o elimina un archivo con su `If-Match`                                   |
| `POST /api/v1/memories/{id}/files/move`               | Cambia el nombre con `{source, destination}` y el `If-Match` del archivo de origen |
| `GET /api/v1/memories/{id}/revisions` / `/{seq}`      | Consulta el historial y los fragmentos modificados                                 |
| `POST /api/v1/memories/{id}/revisions/{seq}/restore`  | Restaura una revisión anterior y registra el cambio en un nuevo commit             |

## Memorias de registros

1. **Crea un proveedor de memoria:** registra `mem0_platform` (`https://api.mem0.ai`) o `mem0_oss` autohospedado (`config.base_url`) mediante `POST /api/v1/memory-providers` y verifica la conexión con `POST /api/v1/memory-providers/{provider_id}/test`.
2. **Crea la memoria de registros:**

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "User facts", "type": "mem0_platform", "provider_id": "memprov_...",
       "guide": "Record one stable fact about the user per record."}'
```

### Lee y edita registros

Al iniciar la ejecución, `recall` (`true` de forma predeterminada) añade al contexto los registros más relevantes, hasta el límite de `memory.recall_limit` (5 de forma predeterminada). Administra los registros directamente con `/api/v1/memories/{id}/records`: `GET` para paginar, `POST .../search` con `{query}` para buscar, `POST` con `{text}` para crear, `PUT .../{record_id}` con `{text}` para actualizar y `DELETE .../{record_id}` para eliminar.

## Monta una memoria en un hilo

Puedes adjuntar hasta 8 memorias independientes por hilo con el `If-Match` **del hilo**. Para definir los montajes predeterminados de un agente, usa `agent.config.memory_mounts`:

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d '{"name": "team", "memory_id": "mem_...", "access": "write"}'
```

Al activar el [conjunto de herramientas](tools.md#built-in-toolsets) `memory`, los montajes de memorias de archivos exponen `memory_file_*` ([herramientas de archivos](../a13n-harness/memory.md#what-the-model-gets)) y los de memorias de registros exponen `memory_record_*`. Los montajes con acceso `read` exponen solo herramientas de lectura y búsqueda.
