---
title: Memoria
description: Conecta memorias de archivos con control de versiones o almacenes de registros semánticos de Mem0 a los agentes de Harness para conservar conocimientos y preferencias de usuario entre hilos.
---

Usa la **memoria** para que los conocimientos de un hilo se conserven y estén disponibles en hilos futuros. Para las tareas y notas de un solo hilo, usa el [estado de trabajo](context.md#working-state).

| Tipo de memoria      | Capacidad                | Cómo lee y escribe el modelo                                                                       |
| -------------------- | ------------------------ | -------------------------------------------------------------------------------------------------- |
| Memoria de archivos  | `FileMemoryCapability`   | Árbol de archivos Markdown en UTF-8 (`DirectoryFileStore`) con verificación de versiones al editar |
| Memoria de registros | `RecordMemoryCapability` | Datos breves (`MEM0_OSS` / `MEM0_PLATFORM`) que se recuperan por similitud semántica               |

## Memoria de archivos

Monta un directorio persistente con `DirectoryFileStore` y `FileMount`. Guarda una instantánea de `MemoryCursors` por hilo junto con `HarnessState` para evitar reenviar en cada turno los archivos que no han cambiado:

```python title="memory_demo.py"
import asyncio
from tempfile import TemporaryDirectory
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import FileMemoryCapability, FileMemoryLimits, FileMount, MemoryCursors
from a13n_harness.providers.memory import DirectoryFileStore


async def main() -> None:
    with TemporaryDirectory() as directory:
        store = DirectoryFileStore(directory)
        cursors = MemoryCursors()
        memory = FileMemoryCapability(
            [FileMount("user", store, "write", always_load=("preferences.md",))],
            limits=FileMemoryLimits(context_bytes=16_384, always_load_bytes=4_096),
            cursors=cursors,
        )
        executable = HarnessBuilder().build(
            AgentSpec(model="openai-responses:gpt-5"),
            output_type=str,
            capabilities=(memory,),
        )
        result = await executable.run("Remember that I prefer concise Chinese replies.")
        print(result.output_or_raise())
        # Persist result.state.model_dump_json() and cursors.snapshot() together.
```

### Qué recibe el modelo

Cada `FileMount` incorpora un índice `<memory-context>` y los archivos de `always_load`, y pone a disposición del modelo las herramientas `memory_file_*`. Los montajes `read` solo exponen `view` y `grep`:

| Herramienta          | Acción                                                                      |
| -------------------- | --------------------------------------------------------------------------- |
| `memory_file_view`   | Lista un directorio o lee un archivo y registra la versión observada        |
| `memory_file_grep`   | Busca líneas en varios archivos (`regex=True` es opcional)                  |
| `memory_file_create` | Crea un archivo (con el campo `description` opcional en el encabezado YAML) |
| `memory_file_edit`   | Sustituye `old_string` por `new_string` y verifica las versiones observadas |
| `memory_file_append` | Agrega texto al final de un archivo existente                               |
| `memory_file_move`   | Cambia el nombre o mueve un archivo                                         |
| `memory_file_delete` | Elimina un archivo en la versión observada                                  |

Si otro hilo modifica simultáneamente un archivo ya leído, la escritura devuelve `read_conflict` para que el modelo vuelva a leerlo antes de reintentar. Implementa `FileStore` de `a13n_harness.providers.memory` para usar una base de datos propia como respaldo de la memoria de archivos.

## Memoria de registros

Asocia un almacén de Mem0 OSS o Mem0 Platform a un espacio de nombres (`namespace`) de una organización o un usuario y agrega `RecordMemoryCapability`:

```python
import httpx2
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import RecordMemoryCapability, RecordMemoryLimits, RecordMount
from a13n_harness.providers.memory import MEM0_OSS  # or MEM0_PLATFORM

async with (
    httpx2.AsyncClient(timeout=30) as http,
    MEM0_OSS.open({"base_url": "http://localhost:8888"}, namespace="alice", http=http) as store,
):
    memory = RecordMemoryCapability(
        [RecordMount("facts", store, "write")],
        limits=RecordMemoryLimits(record_chars=8000, recall_limit=5, recall_bytes=8192),
    )
    executable = HarnessBuilder().build(
        AgentSpec(model="openai-responses:gpt-5"), output_type=str, capabilities=(memory,)
    )
    await executable.run("Remember that I drink green tea.")
```

Al comienzo de cada ejecución, `<memory-recall>` incorpora los registros más cercanos por similitud semántica (`recall=False` desactiva la recuperación automática). Los modelos consultan y modifican registros con `memory_record_search`, `memory_record_list`, `memory_record_add`, `memory_record_update` y `memory_record_delete`. Los montajes `read` solo permiten buscar y listar. Implementa `RecordStore` para usar un backend propio de vectores o de búsqueda.
