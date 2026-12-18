---
title: Mémoire
description: Associez une mémoire sous forme de fichiers versionnés ou un stockage d’enregistrements avec recherche sémantique Mem0 aux agents Harness pour conserver connaissances et préférences d’un fil à l’autre.
---

Utilisez la **mémoire** pour transmettre des connaissances durables d’un fil à l’autre. Pour les tâches et les notes propres à un seul fil, utilisez l’[état de travail](context.md#working-state).

| Type de mémoire             | Capacité                 | Lecture et écriture par le modèle                                                                                 |
| --------------------------- | ------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| Mémoire par fichiers        | `FileMemoryCapability`   | Arborescence de fichiers Markdown UTF-8 (`DirectoryFileStore`) dont la version est vérifiée à chaque modification |
| Mémoire par enregistrements | `RecordMemoryCapability` | Faits succincts (`MEM0_OSS` / `MEM0_PLATFORM`) retrouvés par similarité sémantique                                |

## Mémoire par fichiers

Montez un répertoire persistant avec `DirectoryFileStore` et `FileMount`. Conservez un instantané de `MemoryCursors` par fil avec `HarnessState` pour éviter de renvoyer à chaque tour les fichiers inchangés :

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

### Ce que reçoit le modèle

Chaque `FileMount` injecte un index `<memory-context>` et les fichiers `always_load`, puis expose les outils `memory_file_*`. Les montages `read` exposent uniquement `view` et `grep` :

| Outil                | Action                                                                              |
| -------------------- | ----------------------------------------------------------------------------------- |
| `memory_file_view`   | Lister le contenu d’un répertoire ou lire un fichier en enregistrant la version lue |
| `memory_file_grep`   | Rechercher des lignes dans plusieurs fichiers (`regex=True` en option)              |
| `memory_file_create` | Créer un fichier (champ `description` facultatif dans l’en-tête YAML)               |
| `memory_file_edit`   | Remplacer `old_string` par `new_string` en vérifiant la version lue                 |
| `memory_file_append` | Ajouter du texte à la fin d’un fichier existant                                     |
| `memory_file_move`   | Renommer ou déplacer un fichier                                                     |
| `memory_file_delete` | Supprimer un fichier à condition qu’il soit toujours dans la version lue            |

Si un autre fil modifie un fichier entre sa lecture et son écriture, l’écriture renvoie `read_conflict`. Le modèle relit alors le fichier avant de réessayer. Pour stocker la mémoire par fichiers dans votre propre base de données, implémentez `FileStore` de `a13n_harness.providers.memory`.

## Mémoire par enregistrements

Associez un stockage Mem0 OSS ou Mem0 Platform à un `namespace` propre au tenant ou à l’utilisateur, puis ajoutez `RecordMemoryCapability` :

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

Au début d’une exécution, `<memory-recall>` injecte les enregistrements les plus proches sur le plan sémantique (`recall=False` désactive ce rappel automatique). Les modèles consultent et modifient ces enregistrements avec `memory_record_search`, `memory_record_list`, `memory_record_add`, `memory_record_update` et `memory_record_delete`. Les montages `read` exposent uniquement les outils de recherche et de listage. Implémentez `RecordStore` pour utiliser votre propre moteur de stockage vectoriel ou de recherche.
