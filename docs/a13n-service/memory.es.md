---
title: Memoria
description: Conserva el conocimiento del equipo entre conversaciones, sintetízalo automáticamente con flujos al estilo de Dreams y revisa los cambios propuestos antes de publicarlos.
---

Conserva información a largo plazo entre sesiones con **Memory Spaces** (Markdown estructurado por equipo y sesión, con consolidación automática) o [memorias independientes](standalone-memory.md) (árboles de archivos montados en hilos y registros semánticos de Mem0).

| Necesidad                                                                             | Solución                                                                       |
| ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| Conocimiento compartido del equipo, notas de sesión y propuestas de cambios revisadas | [Memory Spaces](#memory-spaces)                                                |
| Árbol de archivos aislado, con control de versiones y montado en hilos concretos      | [Memoria independiente de archivos](standalone-memory.md#create-a-file-memory) |
| Recuperación de datos breves por similitud semántica                                  | [Memoria de registros con Mem0](standalone-memory.md#record-memories)          |

## Memory Spaces

Cada Memory Space (`POST /api/v1/memory-spaces` con `{"name": "Engineering Guidelines"}` o **Memories → Spaces → Create Space**) organiza los archivos en `global/` y `sessions/{session_id}/`. El archivo `global/MEMORY.md` se carga en el contexto del prompt.

Vincula un espacio a una revisión de un agente o a una sesión:

```json
{
  "memory": {
    "enabled": true,
    "spaces": [{"name": "team_kb", "space_id": "mspace_abc123", "access": "write"}]
  }
}
```

Las ediciones simultáneas de agentes usan comprobaciones optimistas de versión. Si se produce un `read_conflict`, el agente vuelve a leer con `memory_file_view` antes de reintentar. Para saber qué archivos se usaron en una respuesta, consulta **Debug info** en Console o `memory_sources` en el evento `TEXT_MESSAGE_END` del flujo.

### Organización automática y extracción de conversaciones

Configura una política **Organizer** en un espacio (o selecciona **Organize now** en Console) para eliminar notas duplicadas y actualizar `global/MEMORY.md`:

```json
{
  "organization": {
    "enabled": true,
    "model": "model-gemini-pro",
    "check_interval_seconds": 60,
    "cooldown_seconds": 900,
    "trigger": {"type": "change_count", "count": 10}
  }
}
```

### Extrae conocimiento de las conversaciones automáticamente

Envía trabajos puntuales de síntesis o de análisis del historial con `POST /api/v1/memory-organizations` (hasta 100 `session_ids`). Guarda las ediciones en un **árbol de cambios propuestos** aislado (`"output": "candidate"`) para que los administradores puedan comparar ambas versiones en Console (**Review candidate → Apply all changes**) antes de publicar:

```json
{
  "target": {"kind": "space", "id": "mspace_abc123"},
  "model": "model-flagship-reasoning",
  "output": "candidate",
  "instructions": "Extract verified architecture decisions and production deployment policies.",
  "history": {
    "session_ids": ["ses_backend_refactor", "ses_auth_redesign"],
    "after": "2026-10-01T00:00:00Z",
    "max_runs": 50
  }
}
```

## Memorias independientes

<span id="create-a-file-memory"></span> <span id="record-memories"></span> <span id="set-up-a-memory-provider"></span> <span id="create-a-record-memory"></span> <span id="read-and-edit-records"></span> <span id="recall"></span> <span id="mount-a-memory-on-a-thread"></span> <span id="what-agents-get"></span> <span id="files-and-history"></span> <span id="what-the-model-gets"></span>

- [Memorias independientes de archivos y registros](standalone-memory.md)
