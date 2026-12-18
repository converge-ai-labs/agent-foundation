---
title: Référence des mémoires autonomes
description: Créez des mémoires autonomes sous forme de fichiers versionnés ou d’enregistrements sémantiques Mem0, montez-les directement sur les fils de Service et gérez leur historique de révisions.
---

Montez des **mémoires de fichiers** autonomes (arborescences Markdown versionnées dans PostgreSQL) ou des **mémoires d’enregistrements** (stockage vectoriel sémantique Mem0) directement sur les fils si vous n’avez pas besoin d’un [Memory Space](memory.md) partagé.

## Créer une mémoire de fichiers

Créez un stockage de fichiers dans PostgreSQL. La permission `write` est requise. Le champ `guidance.system_preset` accepte `"general"` ou `"journal"` :

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "Team conventions", "type": "postgres",
       "guidance": {"system_preset": "general", "custom": "Record decisions with their reason.", "timezone": "UTC"},
       "always_load": ["README.md"]}'
```

Pour modifier les métadonnées ou `always_load`, appelez `PATCH /api/v1/memories/{id}` avec `If-Match`. Pour supprimer la mémoire, utilisez `DELETE /api/v1/memories/{id}`.

### Fichiers et historique

Consultez, modifiez ou restaurez les fichiers versionnés (64 Kio maximum par fichier, 32 Mio par mémoire) :

| Endpoint                                              | Action                                                                                |
| ----------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `GET /api/v1/memories/{id}/files?prefix=` / `/{path}` | Lister les chemins du répertoire ou lire le contenu d’un fichier et son ETag          |
| `POST /api/v1/memories/{id}/files`                    | Créer un fichier avec `{path, content}`                                               |
| `PUT` / `DELETE /api/v1/memories/{id}/files/{path}`   | Modifier ou supprimer un fichier avec son en-tête `If-Match`                          |
| `POST /api/v1/memories/{id}/files/move`               | Renommer un fichier avec `{source, destination}` et l’en-tête `If-Match` de la source |
| `GET /api/v1/memories/{id}/revisions` / `/{seq}`      | Consulter l’historique des modifications et les blocs du diff                         |
| `POST /api/v1/memories/{id}/revisions/{seq}/restore`  | Restaurer une révision antérieure sous la forme d’un nouveau commit                   |

## Mémoires d’enregistrements

1. **Créez un fournisseur de mémoire :** enregistrez `mem0_platform` (`https://api.mem0.ai`) ou `mem0_oss` auto-hébergé (`config.base_url`) via `POST /api/v1/memory-providers`, puis vérifiez la connexion avec `POST /api/v1/memory-providers/{provider_id}/test`.
2. **Créez la mémoire d’enregistrements :**

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "User facts", "type": "mem0_platform", "provider_id": "memprov_...",
       "guide": "Record one stable fact about the user per record."}'
```

### Lire et modifier les enregistrements

Au début de l’exécution, `recall` (`true` par défaut) injecte les enregistrements les plus pertinents (`memory.recall_limit`, 5 par défaut). Gérez les enregistrements directement via `/api/v1/memories/{id}/records` : `GET` (avec pagination), `POST .../search` (`{query}`), `POST` (`{text}`), `PUT .../{record_id}` (`{text}`) et `DELETE .../{record_id}`.

## Monter une mémoire sur un fil

Associez jusqu’à 8 mémoires autonomes à un fil en utilisant l’en-tête `If-Match` **du fil**. Pour définir des montages par défaut à l’échelle de l’agent, utilisez `agent.config.memory_mounts` :

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d '{"name": "team", "memory_id": "mem_...", "access": "write"}'
```

Quand le [jeu d’outils](tools.md#built-in-toolsets) `memory` est activé, les montages de mémoires de fichiers exposent `memory_file_*` ([outils de fichiers](../a13n-harness/memory.md#what-the-model-gets)) et les montages de mémoires d’enregistrements exposent `memory_record_*`. Les montages en mode `read` exposent uniquement les outils de lecture et de recherche.
