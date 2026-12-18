---
title: Memória
description: Conecte memórias versionadas em arquivos ou repositórios de registros semânticos do Mem0 a agentes Harness para manter conhecimento e preferências de usuários entre threads.
---

Use **Memória** quando uma Thread precisar compartilhar conhecimento persistente com Threads futuras. Para tarefas e notas dentro de uma única Thread, use o [estado de trabalho](context.md#working-state).

| Tipo de memória      | Capacidade               | Como o Modelo lê e grava                                                                           |
| -------------------- | ------------------------ | -------------------------------------------------------------------------------------------------- |
| Memória em arquivos  | `FileMemoryCapability`   | Árvore de arquivos Markdown em UTF-8 (`DirectoryFileStore`), com verificação de versão nas edições |
| Memória em registros | `RecordMemoryCapability` | Fatos breves (`MEM0_OSS` / `MEM0_PLATFORM`) recuperados por similaridade semântica                 |

## Memória em arquivos

Monte um diretório persistente com `DirectoryFileStore` e `FileMount`. Guarde um snapshot de `MemoryCursors` por Thread junto ao `HarnessState` para evitar o reenvio de arquivos que não mudaram a cada turno:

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

### O que o modelo recebe

Cada `FileMount` injeta um índice `<memory-context>` (além dos arquivos de `always_load`) e disponibiliza as ferramentas `memory_file_*`. Montagens `read` disponibilizam apenas `view` e `grep`:

| Ferramenta           | Ação                                                                |
| -------------------- | ------------------------------------------------------------------- |
| `memory_file_view`   | Lista um diretório ou lê um arquivo e registra a versão lida        |
| `memory_file_grep`   | Busca por linhas em vários arquivos (`regex=True` é opcional)       |
| `memory_file_create` | Cria um arquivo (com `description` opcional no front matter YAML)   |
| `memory_file_edit`   | Substitui `old_string` por `new_string` e verifica as versões lidas |
| `memory_file_append` | Acrescenta texto ao final de um arquivo existente                   |
| `memory_file_move`   | Renomeia ou move um arquivo                                         |
| `memory_file_delete` | Exclui um arquivo na versão lida                                    |

Se outra Thread modificar simultaneamente um arquivo já lido, as operações de escrita retornam `read_conflict` para que o Modelo releia o arquivo antes de tentar novamente. Implemente `FileStore` de `a13n_harness.providers.memory` para armazenar a memória em arquivos em um banco de dados de sua escolha.

## Memória em registros

Vincule um armazenamento Mem0 OSS ou Mem0 Platform a um `namespace` de tenant ou usuário e adicione `RecordMemoryCapability`:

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

No início de uma Execução, `<memory-recall>` injeta os registros mais próximos por similaridade semântica (`recall=False` desativa a recuperação automática). Os Modelos consultam e alteram registros com `memory_record_search`, `memory_record_list`, `memory_record_add`, `memory_record_update` e `memory_record_delete`. Montagens `read` disponibilizam apenas busca e listagem. Implemente `RecordStore` para usar um backend vetorial ou de busca personalizado.
