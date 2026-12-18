---
title: Mémoire
description: Conservez les connaissances de l’équipe d’une conversation à l’autre, automatisez leur synthèse à la manière de Dreams et examinez les modifications proposées avant publication.
---

Conservez les connaissances d’une session à l’autre avec les **Memory Spaces** (fichiers Markdown structurés par équipe et par session, avec consolidation automatique) ou les [mémoires autonomes](standalone-memory.md) (arborescences de fichiers montées sur des fils et enregistrements sémantiques Mem0).

| Besoin                                                                            | Solution                                                                   |
| --------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| Connaissances partagées par l’équipe, notes de session et modifications à valider | [Memory Spaces](#memory-spaces)                                            |
| Arborescence de fichiers isolée et versionnée, montée sur des fils précis         | [Mémoire de fichiers autonome](standalone-memory.md#create-a-file-memory)  |
| Retrouver des faits courts par similarité sémantique                              | [Mémoire d’enregistrements via Mem0](standalone-memory.md#record-memories) |

## Memory Spaces

Chaque Memory Space (`POST /api/v1/memory-spaces` avec `{"name": "Engineering Guidelines"}`, ou **Mémoires → Espaces → Créer un espace**) répartit les fichiers entre `global/` (dont `global/MEMORY.md` est chargé dans le contexte du modèle) et `sessions/{session_id}/`.

Associez un espace à une révision d’agent ou à une session :

```json
{
  "memory": {
    "enabled": true,
    "spaces": [{"name": "team_kb", "space_id": "mspace_abc123", "access": "write"}]
  }
}
```

Les modifications concurrentes des agents utilisent une vérification optimiste des versions. En cas de `read_conflict`, l’agent relit le fichier via `memory_file_view` avant de réessayer. Pour savoir quels fichiers ont alimenté une réponse, consultez **Informations de débogage** dans Console ou le champ `memory_sources` de l’événement `TEXT_MESSAGE_END` du flux.

### Organisation automatique et extraction des connaissances des conversations

Configurez une politique **Organisateur** sur un espace (ou cliquez sur **Organiser maintenant** dans Console) pour dédupliquer les notes et actualiser `global/MEMORY.md` :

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

### Extraire automatiquement les connaissances des conversations

Lancez un traitement ponctuel de synthèse ou d’analyse de l’historique via `POST /api/v1/memory-organizations` (au plus 100 `session_ids`). L’option `"output": "candidate"` place les modifications dans une **arborescence proposée** isolée : les administrateurs peuvent ainsi comparer les versions côte à côte dans Console (**Examiner la proposition → Appliquer toutes les modifications**) avant de publier :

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

## Mémoires autonomes

<span id="create-a-file-memory"></span> <span id="record-memories"></span> <span id="set-up-a-memory-provider"></span> <span id="create-a-record-memory"></span> <span id="read-and-edit-records"></span> <span id="recall"></span> <span id="mount-a-memory-on-a-thread"></span> <span id="what-agents-get"></span> <span id="files-and-history"></span> <span id="what-the-model-gets"></span>

- [Mémoires autonomes de fichiers et d’enregistrements](standalone-memory.md)
