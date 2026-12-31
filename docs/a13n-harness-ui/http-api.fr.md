---
title: API HTTP
description: Intégrez vos scripts et applications à l’API HTTP de la WebUI et au point d’accès MCP d’administration pour créer des Threads, piloter des Runs, publier dans la boîte de réception et suivre les mises à jour.
---

Le serveur WebUI expose une API HTTP JSON, des canaux WebSocket et un point d’accès MCP d’administration pour l’automatisation. Authentifiez-vous avec la clé d’instance (`Authorization: Bearer $HUI_API_KEY`) et consultez `/api/openapi.json` ou `/reference/harness-ui-openapi.json` pour le schéma complet.

## Gérer les Projects, les Threads et la boîte de réception via MCP

Connectez un client MCP en Streamable HTTP à `$HUI_URL/api/automation/mcp` avec `Authorization: Bearer <instance-key>` :

- **Projects et Threads :** gérez les Projects avec `list_projects`, `get_project` et `create_project`. Inspectez les conversations avec `list_threads` et `get_thread(thread_id)`, démarrez-en une avec `create_thread(prompt, project_id?)` et utilisez `send_thread_message(thread_id, message)` pour lancer un Run si le Thread est au repos, ou piloter le Run en cours. Filtrez `list_threads` par Project (`project_id` ou `projectless`), Coordinator responsable (`coordinator_thread_id`) ou activité (`active_only` : `true` pour les Threads actifs, `false` pour ceux au repos). Pour créer un Coordinator, fournissez un ID de Project et `coordinator: true`. Pour arrêter un Run, relevez son `receipt_id` actif avec `get_thread`, appelez `stop_thread(thread_id, expected_receipt_id)`, puis vérifiez l’arrêt avec `get_thread`.
- **Publier dans la boîte de réception :** appelez `post_to_inbox(thread_id, kind, title, message)` avec le `thread_id` d’un Thread existant (ordinaire, coordinateur ou Bot), un `kind` (`result`, `needs_human` ou `milestone`) et un `message` Markdown autonome. L’appel renvoie l’`item_id` d’un élément de la [boîte de réception](webui.md#read-your-inbox), sans ajouter de tour à la conversation ni lancer de Run. Il nécessite `inbox.enabled` (voir les [routes HTTP de la boîte de réception](#inbox)).

## Créer un Thread et soumettre une requête

Enregistrez ce script sous `conversation.sh`. Il requiert `HUI_URL` et `HUI_API_KEY` :

```bash title="conversation.sh"
#!/usr/bin/env bash
set -euo pipefail
: "${HUI_URL:?Set the listener origin}"
: "${HUI_API_KEY:?Set the instance key}"

api() {
  local path=$1
  shift
  curl --silent --show-error --fail-with-body \
    -H "Authorization: Bearer $HUI_API_KEY" \
    "$HUI_URL$path" "$@"
}

api /api/setup | jq .
api /api/selectors | jq .
thread=$(api /api/threads -H 'Content-Type: application/json' \
  --data '{"title":"API conversation"}')
thread_id=$(jq -er '.thread_id' <<<"$thread")
printf 'Thread: %s\n' "$thread_id"

receipt=$(api "/api/threads/$thread_id/submit" \
  -H 'Content-Type: application/json' \
  --data '{"parts":["Reply with one short greeting. Do not use tools."]}')
receipt_id=$(jq -er '.receipt_id' <<<"$receipt")
printf 'Receipt: %s\n' "$receipt_id"

while true; do
  operation=$(api "/api/operations/$receipt_id")
  status=$(jq -er '.status' <<<"$operation")
  case "$status" in
    preparing|running) sleep 1 ;;
    completed|suspended|failed|cancelled) break ;;
    *) printf 'Unexpected status: %s\n' "$status" >&2; exit 1 ;;
  esac
done

jq '{status, outcome, failure}' <<<"$operation"
api "/api/threads/$thread_id/transcript" | jq .
if [[ "$status" == suspended ]]; then
  api "/api/threads/$thread_id/decisions" | jq .
fi
```

### Rattacher la conversation à un Project

Choisissez un `project_id` renvoyé par `GET /api/selectors` et passez-le à la création du Thread :

```json
{"title":"Repository conversation","defaults":{"project_id":"project-main"}}
```

Consultez `GET /api/threads/{thread_id}/configuration` pour vérifier les répertoires de travail résolus avant de soumettre une tâche.

### Modifier une opération en cours

- **Piloter :** `POST /api/operations/{receipt_id}/steer` avec `{"parts":["Focus on the configuration files."]}`.
- **Annuler :** `POST /api/operations/{receipt_id}/cancel`.
- **Exécutions d’outils :** listez-les avec `GET /api/threads/{thread_id}/tool-executions` et annulez-les avec `POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel`.

### Répondre aux exécutions d’outils externes

Utilisez l’API réservée au propriétaire pour lister les exécutions externes ouvertes : `GET /api/threads/{thread_id}/tool-executions?kind=external&active=true`. Chaque entrée contient `external.kind`, `external.awaiting_response` et `external.arguments`.

Envoyez `POST /api/threads/{thread_id}/tool-executions/{execution_id}/respond` avec `{"status":"succeeded","value":{"answers":{"Which option?":"Option label"}}}` pour répondre à une question, ou `{"status":"failed","error":"Reason"}` pour signaler un échec. Une réponse acceptée met l’entrée en file pour le Run actif, la place derrière une décision bloquante ou démarre un Run si le Thread est au repos. Renvoyer la même réponse normalisée donne `200`. Une réponse différente à une exécution déjà réglée ou écartée donne `409`. Un Thread archivé refuse les réponses.

`POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel` écarte immédiatement une exécution externe ouverte sans réveiller l’Agent. Les invités d’une conversation partagée ne peuvent ni consulter ni traiter ces exécutions.

## Environnement d’exécution propre à un Run

Remplacez l’environnement, le modèle ou les paramètres de raisonnement pour un seul appel `/submit`, sans modifier la configuration enregistrée du Thread :

```json
{
  "parts": ["Review this project"],
  "environment": {
    "environment_profile_id": "environment-sandbox",
    "local_roots": ["/absolute/path/to/code"],
    "environment_bindings": [],
    "default_environment": "code"
  }
}
```

Utilisez l’alias du répertoire pour `default_environment`. `/absolute/path/to/code` donne `code`. Les sélections déjà enregistrées sous `workspace` et `workspace-N` continuent de désigner les dossiers locaux par leur position.

`/submit` accepte aussi les champs facultatifs `model_id`, `thinking`, `fast` et `reasoning_mode`.

### Corps de requête ordonné

`/submit` et `/steer` à la racine acceptent des chaînes et des identifiants de pièces jointes téléversées, ordonnés dans `parts` :

```json
{
  "parts": [
    "Compare ",
    {"attachment_id": "attachment-first"},
    " with ",
    {"attachment_id": "attachment-second"}
  ]
}
```

Téléversez d’abord les pièces jointes via `POST /api/threads/{thread_id}/attachments`.

## Points d’accès courants

### Décisions, historique et cycle de vie

| Route                                           | Usage                                                            |
| ----------------------------------------------- | ---------------------------------------------------------------- |
| `GET /api/threads/{id}/decisions`               | Lister les questions, approbations ou outils externes en attente |
| `POST /api/threads/{id}/decisions`              | Soumettre des réponses aux décisions                             |
| `GET /api/threads/{id}/inputs` / `/transcript`  | Paginer les tours utilisateur et l’historique complet            |
| `DELETE /api/threads/{id}?expected_version=<v>` | Supprimer définitivement un Thread racine au repos               |

### Modifier les ressources réutilisables

Lisez et modifiez les fichiers YAML avec `GET/PUT /api/configuration/sources/{path}` (par exemple `devices/build.yaml` ou `web_providers/research.yaml`). Gérez les secrets via `/api/auth/keys`.

### Modifier les sélections enregistrées du Thread

Utilisez `PATCH /api/threads/{id}/configuration` ou prévisualisez et appliquez les valeurs par défaut du Project.

### Bot

Gérez la conversation et l’état du Bot qui tourne en continu sous `/api/bot/*`. Voir le [Bot](bot.md).

### Boîte de réception

Lisez et traitez les éléments publiés par les agents via `/api/inbox/*` (voir [Consulter la boîte de réception](webui.md#read-your-inbox)). `GET /api/inbox` renvoie le total `unread_count` et les compteurs par groupe `unread_by_group` pour tous les éléments ouverts, indépendamment de la pagination. Envoyez `{"group":"needs_you"}` pour les questions ou `{"group":"updates"}` pour les résultats et les jalons. `POST /api/inbox/mark-read` marque les éléments du groupe comme lus ; `POST /api/inbox/mark-done` fait aussi passer tous ses éléments ouverts à l’état terminé. Les deux routes renvoient `204 No Content`, couvrent toutes les pages et laissent les autres groupes inchangés.

### Coordinateurs, MCP et outils de l’hôte

- **MCP et connecteurs :** inspectez ou fermez les clients MCP conservés, répondez aux [sollicitations des serveurs MCP](mcp.md#human-input-from-mcp-servers) et gérez les connecteurs OAuth via `/api/mcp/*` et `/api/connectors/*`.
- **Fichiers, Git et terminal de l’hôte :** lorsque le partage de l’ordinateur est activé, parcourez les fichiers (`GET /api/host/files`), consultez les diffs Git (`GET /api/host/git/diff`) et ouvrez des terminaux (`POST /api/host/terminals`).

## Observation de la mémoire

Consultez les fichiers de mémoire globale et de Project ainsi que leurs exécutions de rangement automatique sous `/api/memory/*`.
